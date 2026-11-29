import { spawnSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { mkdtempSync, readFileSync, readdirSync, realpathSync, rmdirSync, statSync, unlinkSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { basename, dirname, join, resolve } from 'node:path';

export const BEND_VERSION = '2.0.40';

const MAX_SOURCE_BYTES = 128 * 1024;
const SOURCE_FILES = {
  'CANDIDATE.bend': ['Base', './DOMAIN.bend'],
  'DOMAIN.bend': ['Base'],
  'LAWS.bend': ['Base', './DOMAIN.bend', './CANDIDATE.bend'],
  'PROOF.bend': ['Base', './DOMAIN.bend', './CANDIDATE.bend', './LAWS.bend'],
};
const REQUIRED_IMPORTS = {
  'LAWS.bend': ['./DOMAIN.bend', './CANDIDATE.bend'],
  'PROOF.bend': ['./LAWS.bend'],
};
const decoder = new TextDecoder('utf-8', { fatal: true });

export function sha256(bytes) {
  return createHash('sha256').update(bytes).digest('hex');
}

export function digestFiles(files) {
  return digestEntries(Object.keys(files).sort().map((name) => [name, sha256(files[name])]));
}

function digestEntries(entries) {
  return sha256(JSON.stringify(entries));
}

function validateImports(name, source) {
  let header = true;
  const imports = new Set();
  for (const rawLine of source.split('\n')) {
    const line = rawLine.trim();
    if (!line || line.startsWith('#')) continue;
    if (header && /^import(\s|$)/.test(line)) {
      // Bend 2.0.40 resolves imports before the kernel sees the submission.
      const parsed = /^import\s+(\S+)(?:\s+as\s+([A-Za-z_]\w*))?\s*(?:#.*)?$/.exec(line);
      const module = parsed?.[1];
      if (!module || !SOURCE_FILES[name].includes(module) || ((module === 'Base') === Boolean(parsed[2]))) {
        throw new Error(`${name}: import outside the verification bundle`);
      }
      imports.add(module);
    } else {
      header = false;
      if (/\bimport\b/.test(line)) throw new Error(`${name}: import outside the module header`);
    }
  }
  for (const module of REQUIRED_IMPORTS[name] ?? []) {
    if (!imports.has(module)) throw new Error(`${name}: must import ${module}`);
  }
}

function snapshot(files) {
  const names = Object.keys(SOURCE_FILES);
  if (Reflect.ownKeys(files).length !== names.length) throw new Error('Expected exactly four Bend files');
  return Object.fromEntries(names.map((name) => {
    const bytes = files[name];
    if (!Object.hasOwn(files, name) || !Buffer.isBuffer(bytes) || !bytes.length || bytes.length > MAX_SOURCE_BYTES) {
      throw new Error(`${name}: a nonempty Buffer of at most ${MAX_SOURCE_BYTES} bytes is required`);
    }
    const copy = Buffer.from(bytes);
    validateImports(name, decoder.decode(copy));
    return [name, copy];
  }));
}

function fileDigest(path) {
  if (!statSync(path).isFile()) throw new Error('Expected a regular toolchain file');
  return sha256(readFileSync(path));
}

export function createChecker({ bend, bendtt, bendEntry }) {
  const backend = realpathSync(bend);
  const kernel = realpathSync(bendtt);
  const entry = bendEntry ? realpathSync(bendEntry) : null;
  const library = entry ? dirname(entry) : resolve(dirname(backend), '../bend2');
  if (entry && basename(entry) !== 'main.ts') throw new Error('Bend source entry must be main.ts');

  function toolchainDigest() {
    const entries = [
      ['backend', fileDigest(backend)],
      ['base', fileDigest(join(library, 'base.bend'))],
      ['bendtt', fileDigest(kernel)],
    ];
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
    const command = entry ? ['--no-install', '--no-env-file', entry, ...args] : args;
    return spawnSync(backend, command, {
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
      const result = run(stage, ['PROOF.bend', '--verdict']);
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
