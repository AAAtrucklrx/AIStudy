"""Two workspaces may explicitly share immutable entries for identical inputs."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import shutil
import threading

import pytest

from aiforstudy.blocks.visual import worker
from aiforstudy.blocks.visual.worker import AnimationCache, file_resource


def inputs(tmp_path):
    source=tmp_path/'source';source.mkdir()
    (source/'video.mp4').write_bytes(b'offline-render-fixture')
    resource=file_resource(source/'video.mp4',kind='mp4')
    return source,resource,AnimationCache(tmp_path/'shared'),'sha256:'+'a'*64


def test_successful_shared_entry_is_never_replaced(tmp_path):
    source,resource,cache,key=inputs(tmp_path)
    first=cache.commit(key,source_dir=source,resources=[resource],extra={'producer':'first'})
    marker=Path(first['cache_dir'])/'reader-marker';marker.touch()
    second=cache.commit(key,source_dir=source,resources=[resource],extra={'producer':'second'})
    assert marker.exists(),'second publisher removed a successful cache entry'
    assert second['producer']=='first'
    assert second['cache_hit'] is True


def test_simultaneous_shared_publish_has_two_valid_receipts(tmp_path,monkeypatch):
    source,resource,cache,key=inputs(tmp_path)
    second_source=tmp_path/'second-workspace/source'
    shutil.copytree(source,second_source)
    sources=[source,second_source]
    barrier=threading.Barrier(2)
    copyfile=shutil.copyfile
    def copied_together(origin,destination,*a,**k):
        result=copyfile(origin,destination,*a,**k)
        if '.tmp-' in str(destination):barrier.wait(timeout=5)
        return result
    monkeypatch.setattr(shutil,'copyfile',copied_together)
    def publish(number):
        try:return AnimationCache(cache.root).commit(key,source_dir=sources[number],resources=[resource],extra={'producer':number})
        except OSError as exc:return exc
    with ThreadPoolExecutor(2) as pool:
        results=list(pool.map(publish,range(2)))
    assert all(isinstance(result,dict) for result in results),results
    assert results[0]['producer']==results[1]['producer']
    assert cache.lookup(key)['resources']==[resource]
    assert not list(cache.root.glob('*.tmp-*'))


def test_lookup_tolerates_concurrent_invalid_entry_cleanup(tmp_path,monkeypatch):
    source,resource,cache,key=inputs(tmp_path)
    cache.commit(key,source_dir=source,resources=[resource])
    digest=worker.digest_file
    def removed_during_read(path):
        shutil.rmtree(cache.path_for(key))
        return digest(path)
    monkeypatch.setattr(worker,'digest_file',removed_during_read)
    assert cache.lookup(key) is None


def test_commit_rejects_changed_source_and_publishes_no_receipt(tmp_path):
    source,resource,cache,key=inputs(tmp_path)
    (source/'video.mp4').write_bytes(b'changed-after-render')
    with pytest.raises(Exception,match='hash|哈希|摘要'):
        cache.commit(key,source_dir=source,resources=[resource])
    assert cache.lookup(key) is None
    assert not list(cache.root.glob('*.tmp-*'))


def test_invalid_entry_can_be_rebuilt(tmp_path):
    source,resource,cache,key=inputs(tmp_path)
    cache.commit(key,source_dir=source,resources=[resource])
    (cache.path_for(key)/'video.mp4').write_bytes(b'corrupt')
    rebuilt=cache.commit(key,source_dir=source,resources=[resource])
    assert rebuilt['cache_hit'] is False
    assert cache.lookup(key)['resources']==[resource]


def test_separate_processes_share_one_successful_publication(tmp_path,monkeypatch):
    import multiprocessing
    source,resource,cache,key=inputs(tmp_path)
    second_source=tmp_path/'second-workspace/source'
    shutil.copytree(source,second_source)
    context=multiprocessing.get_context('fork')
    barrier=context.Barrier(2);receipts=context.Queue()
    original_copy=shutil.copyfile
    def together(origin,destination,*args,**kwargs):
        result=original_copy(origin,destination,*args,**kwargs)
        barrier.wait(timeout=5)
        return result
    monkeypatch.setattr(shutil,'copyfile',together)
    def publish(number,folder):
        try:
            result=AnimationCache(cache.root).commit(key,source_dir=folder,
                resources=[resource],extra={'producer':number})
            receipts.put(result)
        except Exception as exc:
            receipts.put(repr(exc))
    processes=[context.Process(target=publish,args=(i,folder)) for i,folder in enumerate((source,second_source))]
    try:
        for process in processes:process.start()
        result=[receipts.get(timeout=10) for _ in processes]
        for process in processes:process.join(timeout=5)
        assert all(process.exitcode==0 for process in processes)
        assert all(isinstance(receipt,dict) for receipt in result),result
        assert result[0]['producer']==result[1]['producer']
        assert cache.lookup(key)['resources']==[resource]
    finally:
        for process in processes:
            if process.is_alive():process.kill();process.join(timeout=5)
        receipts.close()
