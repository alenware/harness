import { spawnSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { existsSync, mkdtempSync, readFileSync, readdirSync, realpathSync, rmdirSync, statSync, unlinkSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { basename, dirname, join, resolve } from 'node:path';

export const BEND_VERSION = '2.0.40';

const MAX_SOURCE_BYTES = 128 * 1024;
const BUN_ARGS = ['--no-install', '--no-env-file'];
const VERDICT_ARGS = ['PROOF.bend', '--verdict'];
const VERIFIER_MODULES = ['checker.mjs', 'protocol.mjs', 'verify.mjs'];
const decoder = new TextDecoder('utf-8', { fatal: true });

export function bundleFiles(names) {
  const hasDomain = names.includes('DOMAIN.bend');
  const hasSpec = names.includes('SPEC.bend');
  if (hasDomain === hasSpec) throw new Error('Expected exactly one specification module: DOMAIN.bend or SPEC.bend');
  return [hasSpec ? 'SPEC.bend' : 'DOMAIN.bend', 'LAWS.bend', 'CANDIDATE.bend', 'PROOF.bend'];
}

export function sha256(bytes) {
  return createHash('sha256').update(bytes).digest('hex');
}

export function digestFiles(files) {
  return digestEntries(Object.keys(files).sort().map((name) => [name, sha256(files[name])]));
}

function digestEntries(entries) {
  return sha256(JSON.stringify(entries));
}

function validateImports(name, source, allowed, required = []) {
  let header = true;
  const imports = new Set();
  for (const rawLine of source.split('\n')) {
    const line = rawLine.trim();
    if (!line || line.startsWith('#')) continue;
    if (header && /^import(\s|$)/.test(line)) {
      // Bend 2.0.40 resolves imports before the kernel sees the submission.
      const parsed = /^import\s+(\S+)(?:\s+as\s+([A-Za-z_]\w*))?\s*(?:#.*)?$/.exec(line);
      const module = parsed?.[1];
      if (!module || !allowed.includes(module) || ((module === 'Base') === Boolean(parsed[2]))) {
        throw new Error(`${name}: import outside the verification bundle`);
      }
      imports.add(module);
    } else {
      header = false;
      if (/\bimport\b/.test(line)) throw new Error(`${name}: import outside the module header`);
    }
  }
  for (const module of required) {
    if (!imports.has(module)) throw new Error(`${name}: must import ${module}`);
  }
}

function snapshot(files) {
  const keys = Reflect.ownKeys(files);
  const names = bundleFiles(keys);
  if (keys.length !== names.length) throw new Error('Expected exactly four Bend files');
  const [specification] = names;
  const specImport = `./${specification}`;
  const allowedImports = {
    [specification]: ['Base'],
    'LAWS.bend': ['Base', specImport, './CANDIDATE.bend'],
    'CANDIDATE.bend': ['Base', specImport],
    'PROOF.bend': ['Base', specImport, './CANDIDATE.bend', './LAWS.bend'],
  };
  const requiredImports = {
    'LAWS.bend': [specImport, './CANDIDATE.bend'],
    'PROOF.bend': ['./LAWS.bend'],
  };
  return Object.fromEntries(names.map((name) => {
    const bytes = files[name];
    if (!Object.hasOwn(files, name) || !Buffer.isBuffer(bytes) || !bytes.length || bytes.length > MAX_SOURCE_BYTES) {
      throw new Error(`${name}: a nonempty Buffer of at most ${MAX_SOURCE_BYTES} bytes is required`);
    }
    const copy = Buffer.from(bytes);
    validateImports(name, decoder.decode(copy), allowedImports[name], requiredImports[name]);
    return [name, copy];
  }));
}

function fileDigest(path) {
  if (!statSync(path).isFile()) throw new Error('Expected a regular toolchain file');
  return sha256(readFileSync(path));
}

export function createChecker({ bend, bendtt, bendEntry, bubblewrap }) {
  const backend = realpathSync(bend);
  const kernel = realpathSync(bendtt);
  const entry = bendEntry ? realpathSync(bendEntry) : null;
  const sandbox = bubblewrap ? realpathSync(bubblewrap) : null;
  if (sandbox && process.platform !== 'linux') throw new Error('Bubblewrap requires Linux');
  const library = entry ? dirname(entry) : resolve(dirname(backend), '../bend2');
  if (entry && basename(entry) !== 'main.ts') throw new Error('Bend source entry must be main.ts');

  function toolchainDigest() {
    const entries = [
      ['backend', fileDigest(backend)],
      ['base', fileDigest(join(library, 'base.bend'))],
      ['bendtt', fileDigest(kernel)],
      ['verdict command', sha256(JSON.stringify(entry ? [...BUN_ARGS, 'main.ts', ...VERDICT_ARGS] : VERDICT_ARGS))],
    ];
    for (const name of VERIFIER_MODULES) {
      entries.push([`verifier/${name}`, fileDigest(new URL(name, import.meta.url))]);
    }
    if (entry) {
      for (const name of readdirSync(library).filter((name) => name.endsWith('.ts')).sort()) {
        entries.push([`source/${name}`, fileDigest(join(library, name))]);
      }
    }
    return digestEntries(entries);
  }

  const digest = toolchainDigest();
  function run(stage, args) {
    const env = Object.fromEntries(Object.entries(process.env).filter(([name]) =>
      ['path', 'systemroot', 'windir', 'temp', 'tmp', 'tmpdir'].includes(name.toLowerCase())));
    Object.assign(env, {
      BEND_NO_TELEMETRY: '1', BENDTT: kernel, BEND_LIB: join(stage, 'dependencies'),
    });
    const command = (source) => entry ? [...BUN_ARGS, source, ...args] : args;
    const isolated = [
      '--unshare-all', '--die-with-parent', '--clearenv', '--tmpfs', '/',
      '--dir', '/tool', '--dir', '/tool/bin', '--dir', '/tool/bend2', '--dir', '/tmp', '--proc', '/proc', '--dev', '/dev',
      '--ro-bind', backend, '/tool/bin/bend', '--ro-bind', kernel, '/tool/bin/bendtt',
      '--bind', stage, '/work', '--chdir', '/work',
      '--setenv', 'HOME', '/tmp', '--setenv', 'TMPDIR', '/tmp',
      '--setenv', 'BEND_NO_TELEMETRY', '1', '--setenv', 'BENDTT', '/tool/bin/bendtt',
      '--setenv', 'BEND_LIB', '/work/dependencies',
    ];
    if (sandbox) {
      for (const folder of ['/lib', '/lib64', '/usr/lib', '/usr/lib64']) {
        if (existsSync(folder)) isolated.push('--ro-bind', folder, folder);
      }
      const sources = entry ? readdirSync(library).filter(name => name.endsWith('.ts')) : [];
      for (const name of ['base.bend', ...sources]) {
        isolated.push('--ro-bind', join(library, name), `/tool/bend2/${name}`);
      }
    }
    return spawnSync(sandbox ?? backend, sandbox
      ? [...isolated, '--', '/tool/bin/bend', ...command('/tool/bend2/main.ts')]
      : command(entry), {
      cwd: stage, env, encoding: 'utf8', timeout: 90_000, maxBuffer: 1024 * 1024,
      stdio: ['ignore', 'pipe', 'pipe'], windowsHide: true,
    });
  }

  function check(files) {
    const input = snapshot(files);
    if (toolchainDigest() !== digest) throw new Error('Bend toolchain changed before verification');
    const stage = mkdtempSync(join(tmpdir(), 'harness-bend-'));
    const written = [];
    try {
      const release = run(stage, ['--help']);
      if (release.status !== 0 || !release.stdout.startsWith(`Bend ${BEND_VERSION}:`)) {
        throw new Error(`Cannot start Bend ${BEND_VERSION}`, { cause: release.error });
      }
      for (const [name, bytes] of Object.entries(input)) {
        const file = join(stage, name);
        writeFileSync(file, bytes, { flag: 'wx', mode: 0o600 });
        written.push(file);
      }
      const result = run(stage, VERDICT_ARGS);
      const verdict = result.stdout?.trim();
      if (result.error || result.status !== 0 || verdict !== 'ALL PROOFS CHECK' || result.stderr?.trim()) {
        const error = new Error('Bend rejected the proof', { cause: result.error });
        error.diagnostics = result.error?.message ?? [result.stdout, result.stderr].filter(Boolean).join('\n').trim();
        throw error;
      }
      if (toolchainDigest() !== digest) throw new Error('Bend toolchain changed during verification');
      return verdict;
    } finally {
      for (const file of written) unlinkSync(file);
      rmdirSync(stage);
    }
  }
  return Object.freeze({ digest, check });
}
