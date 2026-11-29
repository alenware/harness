// Trusted local fixtures only. This demo runs Bend and signs receipts without a sandbox.
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { generateKeyPairSync, randomBytes } from 'node:crypto';
import { mkdirSync, readdirSync, unlinkSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { parseArgs } from 'node:util';
import { bundleFiles, createChecker, sha256 } from './checker.mjs';
import { attest, lawsDigest, publicId, readRegular, replay, signSubmission, verifyReceipt } from './protocol.mjs';

const root = dirname(fileURLToPath(import.meta.url));
const { values } = parseArgs({ options: {
  bend: { type: 'string' }, bendtt: { type: 'string' }, 'bend-entry': { type: 'string' },
  out: { type: 'string' }, 'litesvm-test': { type: 'string' },
  fixtures: { type: 'string' }, 'rejected-candidate': { type: 'string' },
} });
assert(values.bend && values.bendtt && values.out && (!values.fixtures || values['rejected-candidate']),
  'Usage: node demo.mjs --bend BEND --bendtt BENDTT --out NEW_DIR [--bend-entry MAIN] [--litesvm-test TEST] [--fixtures DIR --rejected-candidate FILE]');

const out = resolve(values.out);
const checkerOptions = { bend: resolve(values.bend), bendtt: resolve(values.bendtt), bendEntry: values['bend-entry'] && resolve(values['bend-entry']) };
const checker = createChecker(checkerOptions);
const fixtureDir = values.fixtures ? resolve(values.fixtures) : join(root, 'fixtures');
const files = bundleFiles(readdirSync(fixtureDir));
const artifacts = Object.fromEntries(files.map((name) => [name, readRegular(join(fixtureDir, name))]));
const author = generateKeyPairSync('ed25519');
const funder = generateKeyPairSync('ed25519');
const verifiers = Array.from({ length: 2 }, () => generateKeyPairSync('ed25519'));
const policy = {
  network: 'litesvm', program: 'J4yy55LisaE1tdVpVib57K43cr7mHzb95KBkgk4izt8N',
  bounty: randomBytes(32).toString('hex'), lawsDigest: lawsDigest(artifacts), checkerDigest: checker.digest,
  funder: publicId(funder.publicKey), verifiers: verifiers.map(({ publicKey }) => publicId(publicKey)),
  threshold: 2, deadlineSlot: '500',
};
const bundle = { artifacts, submission: signSubmission(policy, artifacts, author.privateKey) };
const receipts = verifiers.map(({ privateKey }) => attest(policy, bundle, checker, () => privateKey));
const checked = replay(policy, bundle, checker);
for (const receipt of receipts) verifyReceipt(policy, checked, receipt);

const source = artifacts['CANDIDATE.bend'].toString('utf8');
const mutated = values['rejected-candidate'] ? readRegular(resolve(values['rejected-candidate']))
  : Buffer.from(source.replace('D.minimum(upper, target)', 'D.maximum(upper, target)'));
assert(!mutated.equals(artifacts['CANDIDATE.bend']), 'Expected candidate mutation');
const changed = { ...artifacts, 'CANDIDATE.bend': mutated };
assert.throws(() => replay(policy, { ...bundle, artifacts: changed }, checker), /do not match the signed submission/);
const rejected = { artifacts: changed, submission: signSubmission(policy, changed, author.privateKey) };
assert.throws(() => attest(policy, rejected, checker, () => verifiers[0].privateKey), (error) => {
  return /SOME PROOFS FAIL/.test(`${error.diagnostics ?? ''}\n${error.message}`);
});
assert.throws(() => attest(policy, bundle, checker, () => author.privateKey), /not an authorized verifier/);

mkdirSync(out);
const bundleDir = join(out, 'bundle');
mkdirSync(bundleDir);
for (const name of files) writeFileSync(join(bundleDir, name), artifacts[name], { flag: 'wx' });
function writeJson(path, value) {
  writeFileSync(path, `${JSON.stringify(value, null, 2)}\n`, { flag: 'wx' });
}
writeJson(join(bundleDir, 'submission.json'), bundle.submission);
const policyFile = join(out, 'bounty-policy.json');
const receiptFile = join(out, 'receipt.json');
const secondReceiptFile = join(out, 'receipt-2.json');
writeJson(policyFile, policy);
writeJson(receiptFile, receipts[0]);
writeJson(secondReceiptFile, receipts[1]);

const args = ['replay', '--policy', policyFile, '--bundle', bundleDir,
  '--bend', checkerOptions.bend, '--bendtt', checkerOptions.bendtt, '--trusted-local-fixtures'];
if (checkerOptions.bendEntry) args.push('--bend-entry', checkerOptions.bendEntry);
function runReplay(...paths) {
  const receiptArgs = paths.flatMap((path) => ['--receipt', path]);
  return spawnSync(process.execPath, [join(root, 'verify.mjs'), ...args, ...receiptArgs], { encoding: 'utf8', timeout: 120_000 });
}
const forward = runReplay(receiptFile, secondReceiptFile);
const reversed = runReplay(secondReceiptFile, receiptFile);
for (const result of [runReplay(), forward, reversed]) {
  assert.equal(result.status, 0, result.error?.message ?? result.stderr);
  assert.deepEqual(JSON.parse(result.stdout), checked);
}
assert.equal(forward.stdout, reversed.stdout, 'Receipt order must not change the replay result');
const duplicate = runReplay(receiptFile, receiptFile);
assert.equal(duplicate.status, 1);
assert.match(duplicate.stderr, /two distinct verifiers/);
const invalidReceiptFile = join(out, 'receipt-invalid.json');
writeJson(invalidReceiptFile, { ...receipts[1], signature: receipts[0].signature });
try {
  const invalid = runReplay(receiptFile, invalidReceiptFile);
  assert.equal(invalid.status, 1);
  assert.match(invalid.stderr, /Receipt does not match/);
} finally {
  unlinkSync(invalidReceiptFile);
}
console.log('CLI RECEIPTS          accepted both orders and rejected duplicate and invalid signatures');

const evidence = {
  policy, submission: bundle.submission, receipts, checked,
  replay: 'The CLI verified both receipts in either order without a signing key and rejected a duplicate signer.',
  rejected: ['different candidate bytes', 'signed but invalid candidate proof', 'wrong verifier key'],
  rejectedCandidateDigest: rejected.submission.candidateDigest,
};
if (values['litesvm-test']) {
  const keyHex = (key, field) => Buffer.from(key.export({ format: 'jwk' })[field], 'base64url').toString('hex');
  const result = spawnSync(resolve(values['litesvm-test']), ['--ignored', '--exact', '--nocapture', 'pay_bend_verified_submission'], {
    encoding: 'utf8', timeout: 120_000,
    input: `${keyHex(author.privateKey, 'd')}\n${keyHex(funder.privateKey, 'd')}\n`,
    env: { ...process.env,
      BEND_ESCROW_AUTHOR: keyHex(author.publicKey, 'x'),
      BEND_ESCROW_VERIFIER_1: keyHex(verifiers[0].publicKey, 'x'),
      BEND_ESCROW_VERIFIER_2: keyHex(verifiers[1].publicKey, 'x'),
      BEND_ESCROW_PROGRAM: policy.program, BEND_ESCROW_BOUNTY_ID: policy.bounty,
      BEND_ESCROW_POLICY: checked.policyDigest, BEND_ESCROW_DEADLINE: policy.deadlineSlot,
      BEND_ESCROW_LAWS: policy.lawsDigest, BEND_ESCROW_CHECKER: policy.checkerDigest,
      BEND_ESCROW_CANDIDATE: bundle.submission.candidateDigest, BEND_ESCROW_PROOF: bundle.submission.proofDigest,
      BEND_ESCROW_REJECTED_CANDIDATE: rejected.submission.candidateDigest,
      BEND_ESCROW_ED25519_MESSAGE: Buffer.from(checked.receiptMessage, 'base64').toString('hex'),
      BEND_ESCROW_ED25519_SIGNATURE_1: Buffer.from(receipts[0].signature, 'base64').toString('hex'),
      BEND_ESCROW_ED25519_SIGNATURE_2: Buffer.from(receipts[1].signature, 'base64').toString('hex'),
    },
  });
  const log = [result.stdout, result.stderr].filter(Boolean).join('\n').trim();
  assert.equal(result.status, 0, result.error?.message ?? log);
  assert.match(log, /1 passed; 0 failed/);
  assert.match(log, /RECEIPT RELAYED/);
  assert.match(log, /BEND-REJECTED CODE/);
  assert.match(log, /THRESHOLD CHECKS/);
  assert.match(log, /VERIFIED SUBMISSION\s+2000000000 lamports paid/);
  assert.match(log, /REPLAYED CLAIM\s+rejected/);
  assert.equal(log.match(/^LITESVM PAYOUT SIGNATURE /gm)?.length, 1);
  evidence.litesvm = { programDigest: sha256(readRegular(join(root, 'escrow/target/deploy/speed_limiter_escrow.so'), 32 * 1024 * 1024)), log };
  console.log(log);
}
writeJson(join(out, 'evidence.json'), evidence);
console.log(`Exact signed delivery ${checked.submissionDigest} replayed with both receipt orders. Evidence: ${out}`);
