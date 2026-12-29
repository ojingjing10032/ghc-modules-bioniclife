#!/usr/bin/env node
import { spawn } from 'node:child_process';
import { existsSync } from 'node:fs';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { pythonOf } from '../core/python.js';

function fail(message) {
  console.error('[bionic-mcp] ' + message);
  process.exit(1);
}

const target = String(process.argv[2] || '').trim();
if (!target) {
  fail('用法：node launcher.js <life-data|life-media|antiba>');
}
const script = join(fileURLToPath(new URL('.', import.meta.url)), target, 'server.py');
const python = pythonOf(process.env.GHC_DSH_HOME || process.env.DSH_HOME || '');
const windowless = python.replace(/python\.exe$/i, 'pythonw.exe'); // venv stub 重执行会弹默认终端窗口（CreationFlags 不继承），pythonw 永不分配控制台；stdio 管道句柄照常继承
const exe = windowless !== python && existsSync(windowless) ? windowless : python;
const env = { ...process.env, PYTHONUTF8: '1', PYTHONIOENCODING: 'utf-8' }; // stdio 强制 UTF-8（MCP 协议要求）
const child = spawn(exe, [script], { stdio: 'inherit', env });
child.on('error', (error) => fail(String(error && error.message || error)));
child.on('exit', (code) => process.exit(code ?? 1));
