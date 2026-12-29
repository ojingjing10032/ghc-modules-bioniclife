import { existsSync } from 'node:fs';
import { join } from 'node:path';

export function pythonOf(dshHome) {
  const explicit = String(process.env.GHC_PYTHON || process.env.PYTHON || '').trim();
  if (explicit) return explicit;
  const home = String(dshHome || process.env.GHC_DSH_HOME || process.env.DSH_HOME || '').trim();
  if (home) {
    const venv = join(home, 'ghc-modules-bioniclife', 'runtime', 'venv', 'Scripts', 'python.exe');
    if (existsSync(venv)) return venv;
    const posixVenv = join(home, 'ghc-modules-bioniclife', 'runtime', 'venv', 'bin', 'python');
    if (process.platform !== 'win32' && existsSync(posixVenv)) return posixVenv;
  }
  return process.platform === 'win32' ? 'python' : 'python3';
}
