'use strict';

const path = require('path');
const { spawn } = require('child_process');

const name = process.argv[2];
if (!name) {
  console.error('usage: run-mcp.js <package-name> [args...]');
  process.exit(1);
}

const root = path.resolve(__dirname, '..');
const pkgDir = path.join(root, 'runtime', 'mcp', 'node_modules', name);
const pkg = require(path.join(pkgDir, 'package.json'));
let rel = pkg.bin;
if (rel && typeof rel === 'object') {
  rel = rel[name.split('/').pop()] || Object.values(rel)[0];
}
if (!rel) {
  console.error('No bin entry in ' + name);
  process.exit(1);
}

const script = path.resolve(pkgDir, rel);
const child = spawn(process.execPath, [script, ...process.argv.slice(3)], {
  stdio: 'inherit',
  env: process.env,
  windowsHide: true,
});
child.on('exit', (code) => process.exit(code == null ? 1 : code));
child.on('error', (error) => {
  console.error(error.message);
  process.exit(1);
});
