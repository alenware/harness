import { createPrivateKey, createPublicKey, sign, verify } from 'node:crypto';
import { closeSync, fstatSync, lstatSync, openSync, readdirSync, readSync } from 'node:fs';
import { join } from 'node:path';
import { bundleFiles, digestFiles, sha256 } from './checker.mjs';

export const files = bundleFiles(['DOMAIN.bend']);
const policyFields = ['network', 'program', 'bounty', 'lawsDigest', 'checkerDigest', 'verifier'];
const submissionFields = ['author', 'candidateDigest', 'proofDigest', 'signature'];
const receiptFields = ['submissionDigest', 'verdict', 'signature'];
const hashPattern = /^[a-f0-9]{64}$/;
const encode = (value) => Buffer.from(JSON.stringify(value), 'utf8');

function fieldsMatch(value, names) {
  if (value === null || typeof value !== 'object' || Array.isArray(value)
      || Object.keys(value).length !== names.length || !names.every((name) => typeof value[name] === 'string')) {
    throw new Error(`Expected string fields: ${names.join(', ')}`);
  }
}

function canonicalBase64(value) {
  if (typeof value !== 'string') throw new Error('Expected base64 string');
  const bytes = Buffer.from(value, 'base64');
  if (bytes.toString('base64') !== value) throw new Error('Expected canonical base64');
  return bytes;
}

function publicKey(value) {
  const der = canonicalBase64(value);
  const key = createPublicKey({ key: der, format: 'der', type: 'spki' });
  if (key.asymmetricKeyType !== 'ed25519' || publicId(key) !== value) {
    throw new Error('Expected canonical Ed25519 public key');
  }
  return key;
}

export function publicId(key) {
  return key.export({ type: 'spki', format: 'der' }).toString('base64');
}

function policyBytes(policy) {
  fieldsMatch(policy, policyFields);
  if (!/^[a-z0-9-]{1,32}$/.test(policy.network)
      || !/^[1-9A-HJ-NP-Za-km-z]{32,44}$/.test(policy.program)
      || ![policy.bounty, policy.lawsDigest, policy.checkerDigest].every((value) => hashPattern.test(value))) {
    throw new Error('Invalid bounty policy');
  }
  publicKey(policy.verifier);
  return encode(['dev3pack/bend-policy/v1', ...policyFields.map((key) => policy[key])]);
}

function submissionBytes(policy, submission) {
  return encode([
    'dev3pack/bend-submission/v1', sha256(policyBytes(policy)), submission.author,
    submission.candidateDigest, submission.proofDigest,
  ]);
}

function receiptBytes(policy, submissionDigest) {
  return encode(['dev3pack/bend-receipt/v1', sha256(policyBytes(policy)), submissionDigest, 'accepted']);
}

export function readRegular(path, limit = 128 * 1024) {
  const before = lstatSync(path);
  if (!before.isFile() || before.size > limit) throw new Error(`Expected regular file within size limit: ${path}`);
  const fd = openSync(path, 'r');
  try {
    const actual = fstatSync(fd);
    if (!actual.isFile() || actual.dev !== before.dev || actual.ino !== before.ino || actual.size !== before.size) {
      throw new Error(`File changed before reading: ${path}`);
    }
    const bytes = Buffer.alloc(actual.size + 1);
    let length = 0;
    while (length < bytes.length) {
      const count = readSync(fd, bytes, length, bytes.length - length, null);
      if (count === 0) break;
      length += count;
    }
    if (length !== actual.size) throw new Error(`File changed while reading: ${path}`);
    return bytes.subarray(0, length);
  } finally {
    closeSync(fd);
  }
}

export function readJson(path) {
  return JSON.parse(readRegular(path).toString('utf8'));
}

export function loadBundle(path) {
  if (!lstatSync(path).isDirectory()) throw new Error('Bundle must be a regular directory');
  const names = bundleFiles(readdirSync(path));
  return {
    submission: readJson(join(path, 'submission.json')),
    artifacts: Object.fromEntries(names.map((name) => [name, readRegular(join(path, name))])),
  };
}

export function lawsDigest(artifacts) {
  const [specification] = bundleFiles(Object.keys(artifacts));
  return digestFiles({ [specification]: artifacts[specification], 'LAWS.bend': artifacts['LAWS.bend'] });
}

export function signSubmission(policy, artifacts, key) {
  const submission = {
    author: publicId(createPublicKey(key)),
    candidateDigest: sha256(artifacts['CANDIDATE.bend']),
    proofDigest: sha256(artifacts['PROOF.bend']),
  };
  return { ...submission, signature: sign(null, submissionBytes(policy, submission), key).toString('base64') };
}

export function replay(policy, bundle, checker) {
  const { submission, artifacts } = bundle;
  const policyDigest = sha256(policyBytes(policy));
  fieldsMatch(submission, submissionFields);
  if (lawsDigest(artifacts) !== policy.lawsDigest || checker.digest !== policy.checkerDigest) {
    throw new Error('Laws or checker do not match the bounty policy');
  }
  if (sha256(artifacts['CANDIDATE.bend']) !== submission.candidateDigest
      || sha256(artifacts['PROOF.bend']) !== submission.proofDigest) {
    throw new Error('Candidate or proof bytes do not match the signed submission');
  }
  const message = submissionBytes(policy, submission);
  const signature = canonicalBase64(submission.signature);
  if (signature.length !== 64 || !verify(null, message, publicKey(submission.author), signature)) {
    throw new Error('Invalid author signature');
  }
  const verdict = checker.check(artifacts);
  if (verdict !== 'ALL PROOFS CHECK') throw new Error('No positive BendTT verdict');
  return { policyDigest, submissionDigest: sha256(message), verdict };
}

export function attest(policy, bundle, checker, key) {
  if (key.asymmetricKeyType !== 'ed25519' || publicId(createPublicKey(key)) !== policy.verifier) {
    throw new Error('Signer is not the authorized verifier');
  }
  const checked = replay(policy, bundle, checker);
  return {
    submissionDigest: checked.submissionDigest,
    verdict: 'accepted',
    signature: sign(null, receiptBytes(policy, checked.submissionDigest), key).toString('base64'),
  };
}

export function verifyReceipt(policy, checked, receipt) {
  fieldsMatch(receipt, receiptFields);
  const signature = canonicalBase64(receipt.signature);
  if (checked.policyDigest !== sha256(policyBytes(policy)) || receipt.verdict !== 'accepted'
      || receipt.submissionDigest !== checked.submissionDigest || signature.length !== 64
      || !verify(null, receiptBytes(policy, checked.submissionDigest), publicKey(policy.verifier), signature)) {
    throw new Error('Receipt does not match the verified delivery and authorized verifier');
  }
}

export function readSigningKey(path) {
  return createPrivateKey(readRegular(path, 4096));
}
