"""Pinned, offline PCM cache for independently running native speech workers."""
import hashlib
import json
from pathlib import Path
import shutil
from .narration_providers import _wave_info
from ...providers.runtime_paths import dependency_path


def digest(path):
    h=hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda:stream.read(8*1024*1024),b''): h.update(chunk)
    return h.hexdigest()


def cache_key(text, identity):
    return hashlib.sha256(json.dumps({'text':text,'identity':identity},ensure_ascii=False,sort_keys=True,allow_nan=False).encode()).hexdigest()


class LocalCacheBackend:
    """No synthesis fallback: a worker must first publish a verified PCM entry."""
    def __init__(self, config, *, workspace_root=None):
        self.config=config
        self.source=json.loads(json.dumps(config['identity']))
        self.cache=dependency_path(config['cache_dir'], workspace_root)

    def synthesize(self,text,destination):
        key=cache_key(text,self.source);folder=self.cache/key
        try:
            result=json.loads((folder/'result.json').read_text())
            audio=folder/'audio.wav'
            if (result.get('cache_key')!=key or result.get('audio_sha256')!=digest(audio)
                    or result.get('identity')!=self.source or result.get('text')!=text):
                raise ValueError('identity/hash mismatch')
            info=_wave_info(audio.read_bytes())
        except (OSError,ValueError,KeyError) as exc:
            raise ValueError(f'Local narration cache missing or invalid ({key}); run the pinned worker; no fallback') from exc
        shutil.copyfile(audio,destination)
        return {**info,'alignment':{'status':'unavailable','tracks':[]},'local_cache_key':key}


def worker_identity(manifest, runtime=None):
    hashes={f["file"]:f["sha256"] for f in manifest["files"]}
    identity={
        'implementation':{name:digest(Path(__file__).with_name(name))
                          for name in ('local_narration.py','local_speech_worker.py')},
        'manifest_sha256':hashlib.sha256(json.dumps(manifest,ensure_ascii=False,sort_keys=True,allow_nan=False).encode()).hexdigest(),
        'backend':'local-qwen3-tts','adapter_version':'local-pcm-cache-1',
        'model':manifest['repo'],'revision':manifest['revision'],'files':hashes,
        'voice':'serena','language':'chinese','seed':20261115,
        'instruction':'用清晰、自然、温和的普通话讲解数学。语速适中，在句意完整的地方停顿，关键术语读清楚。',
        'max_tokens':2304,'stream':False,'mlx_audio_version':'0.6.5','neural':True,
        'normalization':'none; float raw retained; PCM16 conversion only'}
    if runtime is not None:
        identity['native_runtime']=runtime
    return identity


def verify_model_files(model_dir, manifest):
    for item in manifest['files']:
        name=item['file'];path=Path(name)
        if path.is_absolute() or '..' in path.parts or not name:
            raise ValueError('Local Qwen manifest file must be model-relative: '+name)
        path=Path(model_dir)/path
        if not path.is_file() or digest(path)!=item['sha256']:
            raise ValueError('Local Qwen model file differs from verified manifest: '+name)


class AutoLocalQwenBackend(LocalCacheBackend):
    """Cache hit stays CPU-only; a cross-process lock serializes cache misses."""
    def __init__(self, config, *, workspace_root=None):
        import os
        self.paths={}
        for key in ('model_dir','model_manifest','python','cache_dir'):
            value=config.get(key) or os.environ.get(config.get(key+'_env','AIFORSTUDY_TTS_'+key.upper()))
            if not value:raise ValueError('Local Qwen requires '+key+'; configure its explicit path/environment; no fallback')
            self.paths[key]=str(dependency_path(value, workspace_root))
        manifest=json.loads(Path(self.paths['model_manifest']).read_text())
        if manifest.get('status')!='verified_complete':raise ValueError('Local Qwen model manifest must be verified')
        verify_model_files(self.paths['model_dir'],manifest)
        self.runtime=runtime_identity(self.paths['python'])
        super().__init__({'identity':worker_identity(manifest,self.runtime),'cache_dir':self.paths['cache_dir']})
        self.timeout=float(config.get('timeout',900))
        if not 0<self.timeout<=3600:raise ValueError('Local worker timeout must be 0..3600 seconds')
        self.lock=dependency_path(config.get('lock_file') or os.environ.get('AIFORSTUDY_TTS_LOCK_FILE',str(Path.home()/'.cache/aiforstudy/tts-gpu.lock')), workspace_root)

    supports_cancel=True

    def verify_model(self):
        manifest=json.loads(Path(self.paths['model_manifest']).read_text())
        if manifest.get('status')!='verified_complete' or worker_identity(manifest,self.runtime)!=self.source:
            raise ValueError('Local Qwen model manifest/worker changed after configuration; no cache fallback')
        verify_model_files(self.paths['model_dir'],manifest)
        if runtime_identity(self.paths['python'])!=self.runtime:
            raise ValueError('Local Qwen native runtime changed after configuration; no cache fallback')

    def synthesize(self,text,destination,*,cancel=None):
        import fcntl
        import os
        import subprocess
        import tempfile
        import time
        if not isinstance(text,str) or not text.strip():raise ValueError('Nonempty spoken text required')
        check_cancel(cancel)
        self.verify_model()
        receipt=self.cache/cache_key(text,self.source)/'result.json'
        if receipt.exists():return super().synthesize(text,destination)
        self.lock.parent.mkdir(parents=True,exist_ok=True)
        with self.lock.open('a') as lock:
            deadline=time.monotonic()+self.timeout
            while True:
                check_cancel(cancel)
                try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB);break
                except BlockingIOError:
                    if time.monotonic()>=deadline:raise TimeoutError('Local Qwen GPU lock timeout; no fallback')
                    time.sleep(.05)
            try:
                check_cancel(cancel)
                if receipt.exists():return super().synthesize(text,destination)
                self.cache.mkdir(parents=True,exist_ok=True)
                with tempfile.TemporaryDirectory(prefix='.worker-',dir=self.cache) as directory:
                    directory=Path(directory);corpus=directory/'request.json'
                    corpus.write_text(json.dumps({'records':[{'id':cache_key(text,self.source),'comparison_spoken_text':text}]},ensure_ascii=False))
                    argv=[self.paths['python'],'-P','-m','aiforstudy.blocks.media.local_speech_worker','--model-dir',self.paths['model_dir'],
                          '--model-manifest',self.paths['model_manifest'],'--corpus',str(corpus),'--cache-dir',str(self.cache),'--output-config',str(directory/'config.json')]
                    env=dict(os.environ)
                    env['PYTHONPATH']=str(Path(__file__).resolve().parents[3])
                    env.update(HF_HOME=str(self.cache/'hf'), XDG_CACHE_HOME=str(self.cache/'runtime'),
                               HF_HUB_OFFLINE='1', TRANSFORMERS_OFFLINE='1',
                               HF_HUB_DISABLE_IMPLICIT_TOKEN='1', PYTHONDONTWRITEBYTECODE='1')
                    try:
                        run_worker(argv,timeout=self.timeout,env=env,cancel=cancel)
                    except subprocess.CalledProcessError as exc:
                        raise RuntimeError('Local Qwen worker failed; no fallback: '+exc.stderr.decode('utf-8','replace')[-2000:]) from exc
                return super().synthesize(text,destination)
            finally:fcntl.flock(lock,fcntl.LOCK_UN)


def check_cancel(cancel):
    from ...errors import Cancelled
    if cancel is not None and getattr(cancel,'cancelled',False):
        raise Cancelled('Local narration cancelled')


def run_worker(argv, *, timeout, env, cancel=None):
    """Reap the model process (and stop its process group) before releasing GPU."""
    import os,signal,subprocess,time
    check_cancel(cancel)
    process=subprocess.Popen(argv,env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,start_new_session=True)
    deadline=time.monotonic()+timeout
    completed=False
    try:
        while True:
            check_cancel(cancel)
            if time.monotonic()>=deadline:raise subprocess.TimeoutExpired(argv,timeout)
            try:
                stdout,stderr=process.communicate(timeout=min(.05,max(.001,deadline-time.monotonic())))
                check_cancel(cancel)
                if process.returncode:raise subprocess.CalledProcessError(process.returncode,argv,stdout,stderr)
                completed=True
                return subprocess.CompletedProcess(argv,process.returncode,stdout,stderr)
            except subprocess.TimeoutExpired:
                if process.poll() is not None:continue
    finally:
        if not completed:
            try:os.killpg(process.pid,signal.SIGKILL)
            except ProcessLookupError:pass
        process.communicate()


def runtime_identity(python):
    """Read actual native runtime metadata without importing/loading GPU models."""
    import subprocess
    names=('mlx-audio','mlx','numpy','soundfile','transformers','tokenizers','safetensors')
    code='import importlib.metadata as m,json,sys; print(json.dumps({"python":sys.version,"packages":{n:m.version(n) for n in '+repr(names)+'}}))'
    result=json.loads(subprocess.check_output([python,'-I','-c',code],timeout=15,text=True))
    if result['packages']['mlx-audio']!='0.6.5':raise ValueError('Local Qwen requires mlx-audio 0.6.5')
    return {**result, 'interpreter':str(Path(python).absolute()), 'interpreter_sha256':digest(python)}


def narration_dependency_identity(config, *, workspace_root=None):
    if not config or not config.get('enabled',True):return {'enabled':False}
    from .narration import configured_backend
    backend=configured_backend(config, workspace_root=workspace_root)
    result={'source':backend.source}
    if isinstance(backend,AutoLocalQwenBackend):
        backend.verify_model()
        result['runtime']=backend.runtime
        result['model_manifest_sha256']=digest(backend.paths['model_manifest'])
    return result
