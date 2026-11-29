import assert from 'node:assert/strict';
import { mkdtempSync, readFileSync, rmdirSync, unlinkSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import test from 'node:test';
import { BEND_VERSION, createChecker, digestFiles, sha256 } from './checker.mjs';

const bundle = Object.fromEntries(Object.entries({
  'DOMAIN.bend': 'import Base\n',
  'CANDIDATE.bend': 'import ./DOMAIN.bend as Domain\n',
  'LAWS.bend': 'import ./DOMAIN.bend as Domain\nimport ./CANDIDATE.bend as Candidate\n',
  'PROOF.bend': 'import ./LAWS.bend as Laws\n',
}).map(([name, source]) => [name, Buffer.from(source)]));

function checkerFixture(t) {
  const directory = mkdtempSync(join(tmpdir(), 'harness-checker-test-'));
  const base = join(directory, 'base.bend');
  const entry = join(directory, 'main.ts');
  t.after(() => {
    unlinkSync(entry);
    unlinkSync(base);
    rmdirSync(directory);
  });
  writeFileSync(base, 'fixture base');
  writeFileSync(entry, 'fixture entry');
  // These tests fail before the checker runs. No external toolchain is required.
  return { base, checker: createChecker({ bend: process.execPath, bendEntry: entry, bendtt: process.execPath }) };
}

test('file digests use sorted names and exact bytes', () => {
  const files = { beta: Buffer.from('b'), alpha: Buffer.from('a') };
  assert.equal(BEND_VERSION, '2.0.40');
  assert.equal(sha256(Buffer.from('abc')), 'ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad');
  assert.equal(digestFiles(files), sha256(JSON.stringify([['alpha', sha256(files.alpha)], ['beta', sha256(files.beta)]])));
  assert.equal(digestFiles(files), digestFiles({ alpha: files.alpha, beta: files.beta }));
  assert.notEqual(digestFiles(files), digestFiles({ ...files, beta: Buffer.from('b\n') }));
});

test('the checker digest commits to the verifier modules and exact verdict command', (t) => {
  const { base, checker } = checkerFixture(t);
  const backend = sha256(readFileSync(process.execPath));
  const entries = [
    ['backend', backend], ['base', sha256(readFileSync(base))], ['bendtt', backend],
    ['verdict command', sha256(JSON.stringify(['--no-install', '--no-env-file', 'main.ts', 'PROOF.bend', '--verdict']))],
    ...['checker.mjs', 'protocol.mjs', 'verify.mjs'].map(name => [
      `verifier/${name}`, sha256(readFileSync(new URL(name, import.meta.url))),
    ]),
    ['source/main.ts', sha256('fixture entry')],
  ];
  assert.equal(checker.digest, sha256(JSON.stringify(entries)));
});

test('malformed or extra files are rejected before executing Bend', (t) => {
  const { checker } = checkerFixture(t);
  assert.throws(() => checker.check({ ...bundle, 'EXTRA.bend': Buffer.from('import Base') }), /exactly four/);
  assert.throws(() => checker.check({ ...bundle, 'CANDIDATE.bend': '' }), /nonempty Buffer/);
  assert.throws(() => checker.check({ ...bundle, 'CANDIDATE.bend': Buffer.from([0xff]) }), /encoding/);
});

test('verification binds the proof to the frozen laws and the laws to the candidate', (t) => {
  const { checker } = checkerFixture(t);
  assert.throws(() => checker.check({ ...bundle, 'PROOF.bend': Buffer.from('import Base') }), /must import .*LAWS/);
  assert.throws(() => checker.check({ ...bundle, 'LAWS.bend': Buffer.from('import ./DOMAIN.bend as D') }), /must import .*CANDIDATE/);
});

test('SPEC bundles enforce the selected specification and its required imports', (t) => {
  const { base, checker } = checkerFixture(t);
  const { 'DOMAIN.bend': specification, ...modules } = bundle;
  const artifacts = { 'SPEC.bend': specification };
  for (const [name, bytes] of Object.entries(modules)) {
    artifacts[name] = Buffer.from(bytes.toString('utf8').replaceAll('DOMAIN.bend', 'SPEC.bend'));
  }
  writeFileSync(base, 'changed base');
  assert.throws(() => checker.check(artifacts), /toolchain changed before verification/);
  assert.throws(() => checker.check({ ...artifacts, 'DOMAIN.bend': specification }), /exactly one specification module/);
  assert.throws(() => checker.check({ ...artifacts, 'CANDIDATE.bend': bundle['CANDIDATE.bend'] }), /outside the verification bundle/);
  const laws = Buffer.from('import ./CANDIDATE.bend as Candidate\n');
  assert.throws(() => checker.check({ ...artifacts, 'LAWS.bend': laws }), /must import .*SPEC/);
});

test('absolute, outside, Hub and foreign imports are rejected before executing Bend', (t) => {
  const { checker } = checkerFixture(t);
  for (const module of ['../other.bend', '/other.bend', 'demo@1.0.0.0/other.bend', './PROOF.bend']) {
    assert.throws(() => checker.check({ ...bundle, 'CANDIDATE.bend': Buffer.from(`import ${module} as Other`) }), /outside the verification bundle/);
  }
  assert.throws(() => checker.check({ ...bundle, 'CANDIDATE.bend': Buffer.from('def extra() -> Bool: import "outside.js"\n') }), /outside the module header/);
});

test('a checker rejects changes to the pinned toolchain between runs', (t) => {
  const { base, checker } = checkerFixture(t);
  writeFileSync(base, 'new base');
  assert.throws(() => checker.check(bundle), /toolchain changed before verification/);
});
