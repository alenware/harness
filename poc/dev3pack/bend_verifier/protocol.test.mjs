import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { generateKeyPairSync } from 'node:crypto';
import { mkdtempSync, rmdirSync, unlinkSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import test from 'node:test';
import { fileURLToPath } from 'node:url';
import { attest, files, lawsDigest, loadBundle, publicId, readRegular, readSigningKey, replay, signSubmission, verifyReceipt } from './protocol.mjs';

function example() {
  const artifacts = Object.fromEntries(files.map((name) => [name, Buffer.from(name)]));
  const author = generateKeyPairSync('ed25519');
  const verifier = generateKeyPairSync('ed25519');
  const second = generateKeyPairSync('ed25519');
  const checker = { digest: 'c'.repeat(64), check: () => 'ALL PROOFS CHECK' };
  const policy = {
    network: 'litesvm', program: 'J4yy55LisaE1tdVpVib57K43cr7mHzb95KBkgk4izt8N',
    bounty: 'b'.repeat(64), lawsDigest: lawsDigest(artifacts), checkerDigest: checker.digest,
    funder: publicId(author.publicKey), verifiers: [publicId(verifier.publicKey), publicId(second.publicKey)],
    threshold: 2, deadlineSlot: '500',
  };
  return { policy, bundle: { artifacts, submission: signSubmission(policy, artifacts, author.privateKey) }, checker, author, verifier, second };
}

test('public replay reproduces the signed receipt without a private key', () => {
  const { policy, bundle, checker, verifier, second } = example();
  const checked = replay(policy, bundle, checker);
  assert.equal(Buffer.from(checked.receiptMessage, 'base64').length, 320);
  assert.deepEqual(replay(policy, bundle, checker), checked);
  const receipt = attest(policy, bundle, checker, () => verifier.privateKey);
  verifyReceipt(policy, checked, receipt);
  verifyReceipt(policy, checked, attest(policy, bundle, checker, () => second.privateKey));
  assert.throws(() => verifyReceipt(policy, checked, { ...receipt, verifier: publicId(second.publicKey) }), /Receipt does not match/);
  assert.throws(() => verifyReceipt(policy, checked, { ...receipt, verdict: 'failed' }), /Receipt does not match/);
});

test('policy, exact artifact bytes and author signature are checked before Bend', () => {
  const { policy, bundle, checker } = example();
  checker.check = () => assert.fail('Unbound artifacts reached checker');
  for (const name of files) {
    const artifacts = { ...bundle.artifacts, [name]: Buffer.from('changed') };
    assert.throws(() => replay(policy, { ...bundle, artifacts }, checker), /do not match/);
  }
  assert.throws(() => replay(policy, bundle, { ...checker, digest: 'a'.repeat(64) }), /checker do not match/);
  const signature = Buffer.alloc(64).toString('base64');
  assert.throws(() => replay(policy, { ...bundle, submission: { ...bundle.submission, signature } }, checker), /Invalid author signature/);
  assert.throws(() => replay({ ...policy, network: 'another-network' }, bundle, checker), /Invalid author signature/);
  assert.throws(() => replay({ ...policy, threshold: 1 }, bundle, checker), /Invalid bounty policy/);
  assert.throws(() => replay({ ...policy, verifiers: [policy.verifiers[0], policy.verifiers[0]] }, bundle, checker), /Invalid bounty policy/);
  assert.throws(() => replay({ ...policy, verifiers: [...policy.verifiers].reverse() }, bundle, checker), /Invalid author signature/);
});

test('the bounty policy binds the specification filename even when the bytes match', () => {
  const { policy, bundle, checker } = example();
  const { 'DOMAIN.bend': specification, ...modules } = bundle.artifacts;
  const artifacts = { 'SPEC.bend': specification, ...modules };
  assert.notEqual(lawsDigest(artifacts), policy.lawsDigest);
  assert.throws(() => replay(policy, { ...bundle, artifacts }, checker), /Laws or checker do not match/);
});

test('a rejected proof and an unauthorized signer produce no receipt', () => {
  const { policy, bundle, checker, author } = example();
  checker.check = () => 'SOME PROOFS FAIL';
  assert.throws(() => attest(policy, bundle, checker, () => assert.fail('Signing key opened before proof validation')), /No positive/);
  checker.check = () => 'ALL PROOFS CHECK';
  assert.throws(() => attest(policy, bundle, checker, () => author.privateKey), /not an authorized verifier/);
});

test('attest CLI requires sandbox execution even for a trusted replay bundle', () => {
  const cli = fileURLToPath(new URL('verify.mjs', import.meta.url));
  const result = spawnSync(process.execPath, [
    cli, 'attest', '--policy', 'policy.json', '--bundle', 'bundle',
    '--bend', 'bend', '--bendtt', 'bendtt', '--signer', 'unopened.pem', '--trusted-local-fixtures',
  ], { encoding: 'utf8' });
  assert.equal(result.status, 1);
  assert.match(result.stderr, /Usage:.*--bubblewrap/);
});

test('replay CLI requires exactly two files if it is asked to verify receipts', () => {
  const cli = fileURLToPath(new URL('verify.mjs', import.meta.url));
  for (const paths of [['first.json'], ['first.json', 'second.json', 'third.json']]) {
    const result = spawnSync(process.execPath, [
      cli, 'replay', '--policy', 'policy.json', '--bundle', 'bundle',
      '--bend', 'bend', '--bendtt', 'bendtt', '--trusted-local-fixtures',
      ...paths.flatMap((path) => ['--receipt', path]),
    ], { encoding: 'utf8' });
    assert.equal(result.status, 1);
    assert.match(result.stderr, /exactly two --receipt files/);
  }
});

test('bundle reader loads exact bytes and refuses a file over the configured limit', () => {
  const { bundle, verifier } = example();
  const dir = mkdtempSync(join(tmpdir(), 'harness-bundle-test-'));
  const names = [];
  function write(name, bytes) {
    writeFileSync(join(dir, name), bytes, { mode: 0o600 });
    names.push(name);
  }
  try {
    for (const name of files) write(name, bundle.artifacts[name]);
    write('submission.json', JSON.stringify(bundle.submission));
    write('ephemeral.pem', verifier.privateKey.export({ type: 'pkcs8', format: 'pem' }));
    assert.deepEqual(loadBundle(dir), bundle);
    assert.equal(readSigningKey(join(dir, 'ephemeral.pem')).asymmetricKeyType, 'ed25519');
    assert.throws(() => readRegular(join(dir, 'PROOF.bend'), 1), /size limit/);
    const { 'DOMAIN.bend': specification, ...modules } = bundle.artifacts;
    write('SPEC.bend', specification);
    assert.throws(() => loadBundle(dir), /exactly one specification module/);
    unlinkSync(join(dir, 'DOMAIN.bend'));
    names.splice(names.indexOf('DOMAIN.bend'), 1);
    assert.deepEqual(loadBundle(dir), { ...bundle, artifacts: { 'SPEC.bend': specification, ...modules } });
  } finally {
    for (const name of names) unlinkSync(join(dir, name));
    rmdirSync(dir);
  }
});
