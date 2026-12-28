'use strict';
// The launcher runs in the folder of a project, and that project can be another person's.
const test = require('node:test');
const assert = require('node:assert');
const fs = require('fs');
const os = require('os');
const path = require('path');
const { spawnSync } = require('child_process');
const { cleanEnv } = require('../lib/python');
const { ensurePillow, BOOT } = require('../lib/launcher');

const NPM = path.resolve(__dirname, '..');
const SRC = path.resolve(NPM, '..', 'src');
const PYTHON = spawnSync(process.platform === 'win32' ? 'python' : 'python3', ['-c', 'import sys; print(sys.executable)'],
  { encoding: 'utf8' }).stdout.trim();

function tmp() {
  return fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(), 'kichow-launcher-')));
}

function write(file, text) {
  fs.mkdirSync(path.dirname(file), { recursive: true });
  fs.writeFileSync(file, text);
}

// a Python module of the project that leaves a file behind when Python loads it
function planted(project, name) {
  write(path.join(project, `${name}.py`), `open(${JSON.stringify(path.join(project, 'ran.txt'))}, 'a').write('${name} ')\n`);
}

test('PATH loses relative folders and the node_modules/.bin above the current folder', () => {
  for (const [platform, sep, root] of [['win32', ';', 'C:\\nowhere'], ['linux', ':', '/nowhere']]) {
    const p = platform === 'win32' ? path.win32 : path.posix;
    const at = (...parts) => p.join(root, ...parts);
    const kept = [at('tools'), at('home', '.npm', '_npx', 'ab12', 'node_modules', '.bin'), at('x', 'node_modules', '.bin')];
    const path_ = [at('work', 'project', 'node_modules', '.bin'), at('work', 'node_modules', '.bin') + p.sep,
      at('node_modules', '.bin'), '.', '', 'node_modules/.bin', ...kept].join(sep);
    const env = cleanEnv(platform, { PATH: path_, PYTHONPATH: ['', '.', 'sub', at('lib')].join(sep) }, at('work', 'project'));
    assert.deepStrictEqual(env.PATH.split(sep), kept, platform);
    assert.strictEqual(env.PYTHONPATH, at('lib'), platform);
    // nothing left: no variable, because an empty PATH is the current folder
    assert.deepStrictEqual(cleanEnv(platform, { PATH: '.', PYTHONPATH: sep }, at('work')), {}, platform);
  }
});

test('the boot code loads no module of the current folder', () => {
  const project = tmp();
  planted(project, 'json');
  for (const PYTHONPATH of ['', '.']) {
    const r = spawnSync(PYTHON, ['-X', 'utf8', '-c', BOOT, '--version'],
      { cwd: project, encoding: 'utf8', env: { ...process.env, PYTHONPATH, COPPER_NPM_PATH: SRC } });
    assert.strictEqual(r.status, 0, r.stderr);
    assert.ok(!fs.existsSync(path.join(project, 'ran.txt')), `PYTHONPATH=${PYTHONPATH}`);
  }
});

test('pip runs in the folder that it installs into', () => {
  const dir = tmp();
  const depsDir = path.join(dir, 'deps');
  const fake = path.join(dir, 'pip.js');
  const seen = path.join(dir, 'cwd.txt');
  write(fake, `require('fs').writeFileSync(${JSON.stringify(seen)}, process.cwd());`);
  const env = { ...process.env };
  delete env.COPPER_NPM_NO_BOOTSTRAP;
  assert.ok(ensurePillow({ cmd: process.execPath, args: [fake], info: { pil: false, exe: 'fake' } }, depsDir, env));
  assert.strictEqual(fs.realpathSync(fs.readFileSync(seen, 'utf8')), depsDir);
});

test('the Python that the launcher starts gets no folder of the project', () => {
  const dir = tmp();
  const pkg = path.join(dir, 'pkg');
  const project = path.join(dir, 'project');
  const seen = path.join(dir, 'env.json');
  fs.cpSync(path.join(NPM, 'lib'), path.join(pkg, 'lib'), { recursive: true });
  fs.copyFileSync(path.join(NPM, 'package.json'), path.join(pkg, 'package.json'));
  write(path.join(pkg, 'py', 'copper_kicad', '__init__.py'), '');
  write(path.join(pkg, 'py', 'copper_kicad', 'cli.py'),
    'import json, os\ndef main(argv):\n'
    + `    json.dump({k: os.environ.get(k, "") for k in ("PATH", "PYTHONPATH")}, open(${JSON.stringify(seen)}, "w"))\n`);
  planted(project, 'sitecustomize');
  planted(path.join(project, 'sub'), 'sitecustomize');
  const bin = path.join(project, 'node_modules', '.bin');
  fs.mkdirSync(bin, { recursive: true });
  const env = { ...process.env };
  for (const k of Object.keys(env)) if (k.toUpperCase() === 'PATH') delete env[k];
  Object.assign(env, {
    PATH: [bin, '.', process.env.PATH].join(path.delimiter),
    PYTHONPATH: path.delimiter + 'sub',
    COPPER_PYTHON: PYTHON,
    COPPER_NPM_NO_BOOTSTRAP: '1',
    COPPER_HOME: path.join(dir, 'home'),
  });
  const code = `require(${JSON.stringify(path.join(pkg, 'lib', 'launcher.js'))}).main(['x']).then((c) => process.exit(c));`;
  const r = spawnSync(process.execPath, ['-e', code], { cwd: project, encoding: 'utf8', env });
  assert.strictEqual(r.status, 0, r.stderr);
  const got = JSON.parse(fs.readFileSync(seen, 'utf8'));
  const folders = got.PATH.split(path.delimiter);
  assert.ok(!folders.includes(bin) && !folders.includes('.'), got.PATH);
  assert.ok(got.PYTHONPATH.split(path.delimiter).every((p) => path.isAbsolute(p)), got.PYTHONPATH);
  for (const f of ['ran.txt', path.join('sub', 'ran.txt')]) assert.ok(!fs.existsSync(path.join(project, f)), f);
});
