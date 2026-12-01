import { spawnSync } from 'node:child_process';
import { createRequire } from 'node:module';
import { dirname } from 'node:path';
const require = createRequire(import.meta.url);
const target = process.argv[2];
const host = { win: 'win32', linux: 'linux' }[target];
if (!host || process.platform !== host || process.arch !== 'x64') {
  throw Error('请在目标系统的 x64 环境构建，使 Electron、Canvas 与图片库的平台一致。');
}
const electronDist = dirname(require('electron'));
const args = [require.resolve('electron-builder/cli.js'), '--'+target,'--x64','--publish','never','-c.electronDist='+electronDist];
const result = spawnSync(process.execPath,args,{stdio:'inherit'});
if (result.error) throw result.error;
process.exitCode = result.status ?? 1;
