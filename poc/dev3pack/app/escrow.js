/* Anchor IDL codec and the public devnet escrow client. */
window.lawbountyEscrowReady = (async () => {
  "use strict";
  const sdk = window.solanaWeb3;
  const { PublicKey, Connection, Transaction, TransactionInstruction, Ed25519Program } = sdk;
  const response = await fetch("./escrow.idl.json");
  if (!response.ok) throw new Error("Escrow IDL is unavailable.");
  const idl = await response.json();
  if (idl.address !== "3FQMnB4LHxqPQPd53bpsUQo8gNgdZ9Ea8NjJ4CTA56cQ") {
    throw new Error("The IDL is for a different program.");
  }
  const id = new PublicKey(idl.address);
  const rpc = new Connection("https://api.devnet.solana.com", "confirmed");
  const chain = "solana:devnet";
  const devnetScope = "solana:EtWTRABZaYq6iMfeYKouRu166VU2xqa1";
  const utf8 = (value) => new TextEncoder().encode(value);
  const join = (...parts) => {
    const result = new Uint8Array(parts.reduce((n, part) => n + part.length, 0));
    let pos = 0;
    for (const part of parts) { result.set(part, pos); pos += part.length; }
    return result;
  };
  const hex = (array) => Array.from(array, (b) => b.toString(16).padStart(2, "0")).join("");
  const unhex = (value) => {
    if (typeof value !== "string" || !/^[a-f0-9]{64}$/.test(value)) throw new Error("Expected a 32-byte lowercase hex digest.");
    return Uint8Array.from(value.match(/../g), (byte) => parseInt(byte, 16));
  };
  const hash = async (value) => hex(new Uint8Array(await crypto.subtle.digest("SHA-256", value)));
  const spkiPrefix = Uint8Array.from([48, 42, 48, 5, 6, 3, 43, 101, 112, 3, 33, 0]);
  const base64 = (bytes) => btoa(String.fromCharCode(...bytes));
  function base58(bytes) {
    const alphabet = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz";
    let leading = 0;
    while (leading < bytes.length && bytes[leading] === 0) leading++;
    let encoded = "";
    for (let value = BigInt("0x" + hex(bytes)); value > 0n; value /= 58n) encoded = alphabet[Number(value % 58n)] + encoded;
    return "1".repeat(leading) + encoded;
  }
  const from64 = (value) => {
    if (typeof value !== "string" || value.length > 256) throw new Error("Invalid base64 value.");
    const bytes = Uint8Array.from(atob(value), (c) => c.charCodeAt(0));
    if (base64(bytes) !== value) throw new Error("Noncanonical base64 value.");
    return bytes;
  };
  const key = (value) => new PublicKey(value);
  const spki = (value) => base64(join(spkiPrefix, key(value).toBytes()));
  const fromSpki = (value) => {
    const bytes = from64(value);
    if (bytes.length !== 44 || hex(bytes.subarray(0, 12)) !== hex(spkiPrefix)) throw new Error("Expected an Ed25519 verifier public key.");
    return key(bytes.subarray(12));
  };
  const u64 = (value) => {
    const n = BigInt(value);
    if (n < 0n || n > 0xffffffffffffffffn) throw new Error("Value is outside the unsigned 64-bit range.");
    const bytes = new Uint8Array(8);
    new DataView(bytes.buffer).setBigUint64(0, n, true);
    return bytes;
  };
  function encode(type, value) {
    if (type === "u8") return Uint8Array.of(value);
    if (type === "u64") return u64(value);
    if (type === "pubkey") return key(value).toBytes();
    if (type.array && value.length === type.array[1]) {
      return join(...Array.from(value, (item) => encode(type.array[0], item)));
    }
    throw new Error("Unsupported IDL argument.");
  }
  function readAccount(type, account) {
    const data = new Uint8Array(account.data);
    const definition = idl.accounts.find((item) => item.name === type);
    if (!account.owner.equals(id) || hex(data.subarray(0, 8)) !== hex(definition.discriminator)) {
      throw new Error("Account owner or IDL discriminator does not match the deployed escrow.");
    }
    let offset = 8;
    function take(length) {
      const result = data.subarray(offset, offset + length);
      if (result.length !== length) throw new Error("Truncated escrow account.");
      offset += length;
      return result;
    }
    function decode(field) {
      if (field === "u8") return take(1)[0];
      if (field === "bool") return take(1)[0] === 1;
      if (field === "pubkey") return key(take(32)).toBase58();
      if (field === "u64") return new DataView(take(8).slice().buffer).getBigUint64(0, true);
      if (field.array) {
        if (field.array[0] === "u8") return hex(take(field.array[1]));
        return Array.from({ length: field.array[1] }, () => decode(field.array[0]));
      }
      const variant = idl.types.find((item) => item.name === field.defined?.name)?.type.variants[take(1)[0]];
      if (!variant) throw new Error("Unexpected escrow account type.");
      return variant.name;
    }
    return Object.fromEntries(idl.types.find((item) => item.name === type).type.fields.map(
      (field) => [field.name, decode(field.type)]));
  }
  function ix(name, accounts, values = {}) {
    const definition = idl.instructions.find((item) => item.name === name);
    return new TransactionInstruction({
      programId: id,
      keys: definition.accounts.map((account) => ({pubkey: key(accounts[account.name] || account.address),
        isSigner: !!account.signer, isWritable: !!account.writable})),
      data: join(Uint8Array.from(definition.discriminator),
        ...definition.args.map((arg) => encode(arg.type, values[arg.name])))
    });
  }
  const pda = (name, ...seeds) => PublicKey.findProgramAddressSync([utf8(name), ...seeds], id)[0].toBase58();
  function structurePolicy(bounty) {
    return {network: "devnet", program: id.toBase58(), funder: spki(bounty.funder), bounty: bounty.bounty_id,
      lawsDigest: bounty.law_digest, checkerDigest: bounty.checker_digest, deadlineSlot: String(bounty.deadline_slot),
      verifiers: bounty.verifiers.map(spki), threshold: 2};
  }
  const policyDigest = (p) => hash(utf8(JSON.stringify(["dev3pack/bend-policy/2of2", p.network, p.program,
    p.funder, p.bounty, p.lawsDigest, p.checkerDigest, p.deadlineSlot, p.verifiers, p.threshold])));
  const submissionMessage = (digest, submission) => utf8(JSON.stringify(["dev3pack/bend-submission/v2", digest,
    spki(submission.author), submission.candidate_digest, submission.proof_digest]));
  async function receiptInstruction(bounty, submission, receipts) {
    if (receipts.length !== 2) throw new Error("Exactly two public verifier receipts are required.");
    const submissionDigest = await hash(submissionMessage(bounty.policy_digest, submission));
    const bytes = join(utf8("dev3pack/bend-receipt/v2"), id.toBytes(), key(bounty.funder).toBytes(),
      unhex(bounty.bounty_id), unhex(bounty.policy_digest), key(submission.author).toBytes(),
      unhex(bounty.law_digest), unhex(bounty.checker_digest), unhex(submission.candidate_digest),
      unhex(submission.proof_digest), u64(bounty.deadline_slot));
    const authorized = new Set(bounty.verifiers);
    const signed = [];
    for (const receipt of receipts) {
      const verifier = fromSpki(receipt.verifier);
      const signature = from64(receipt.signature);
      if (receipt.verdict !== "accepted" || receipt.submissionDigest !== submissionDigest ||
          !authorized.delete(verifier.toBase58()) || signature.length !== 64) {
        throw new Error("Both distinct authorized verifiers must sign this exact submission.");
      }
      const cryptoKey = await crypto.subtle.importKey("raw", verifier.toBytes(), "Ed25519", false, ["verify"]);
      if (!await crypto.subtle.verify("Ed25519", cryptoKey, signature, bytes)) throw new Error("Invalid verifier signature.");
      signed.push(join(verifier.toBytes(), signature));
    }
    const header = new Uint8Array(30);
    header[0] = 2;
    const offsets = new DataView(header.buffer);
    signed.forEach((_, i) => {
      const keyOffset = 30 + 96 * i;
      const fields = [keyOffset + 32, 65535, keyOffset, 65535, 222, bytes.length, 65535];
      fields.forEach((value, j) => offsets.setUint16(2 + 14 * i + 2 * j, value, true));
    });
    return new TransactionInstruction({programId: Ed25519Program.programId, keys: [], data: join(header, ...signed, bytes)});
  }
  async function send(session, instructions, status) {
    const { wallet, account } = session;
    const metaMask = wallet.name === "MetaMask";
    const feature = wallet.features["solana:signTransaction"];
    const scopedSend = wallet.features["solana:signAndSendTransaction"];
    if (!(account.chains.includes(chain) || (metaMask && account.chains.includes(devnetScope))) ||
        (metaMask ? !scopedSend?.signAndSendTransaction : !feature?.signTransaction)) {
      throw new Error("Connect a wallet account that supports transaction signing on Solana devnet.");
    }
    const { blockhash, lastValidBlockHeight } = await rpc.getLatestBlockhash();
    const tx = new Transaction({feePayer: key(account.address), blockhash, lastValidBlockHeight}).add(...instructions);
    const message = tx.serializeMessage();
    const transaction = tx.serialize({requireAllSignatures:false, verifySignatures:false});
    status("Approve this devnet transaction in your wallet.");
    let signature;
    if (metaMask) {
      // The injected MetaMask sign-only method uses its active scope. The send method selects the requested scope.
      const [result] = await scopedSend.signAndSendTransaction({account, chain:devnetScope, transaction});
      const signer = await crypto.subtle.importKey("raw", key(account.address).toBytes(), "Ed25519", false, ["verify"]);
      if (result.signature?.length !== 64 || !await crypto.subtle.verify("Ed25519", signer, result.signature, message)) {
        throw new Error("MetaMask returned a signature for a different transaction. Check your activity before retrying.");
      }
      signature = base58(result.signature);
    } else {
      const [result] = await feature.signTransaction({account, chain, transaction});
      const signed = Transaction.from(result.signedTransaction);
      if (hex(signed.serializeMessage()) !== hex(message) || !signed.verifySignatures()) throw new Error("Wallet returned a different or invalid transaction.");
      signature = await rpc.sendRawTransaction(signed.serialize(), {maxRetries: 2});
    }
    status("Submitted to devnet. Waiting for confirmation.", signature);
    for (let attempt = 0; attempt < 35; attempt++) {
      const [{value}, height] = await Promise.all([rpc.getSignatureStatuses([signature]), rpc.getBlockHeight()]);
      if (value[0]?.err) throw new Error("Devnet rejected the transaction: " + JSON.stringify(value[0].err));
      if (["confirmed", "finalized"].includes(value[0]?.confirmationStatus)) return signature;
      if (height > lastValidBlockHeight) break;
      await new Promise((resolve) => setTimeout(resolve, 1000));
    }
    throw new Error("Confirmation is unresolved. Check the displayed signature before retrying.");
  }
  return {id, rpc, key, ix, send, pda, hash, unhex, hex, spki, fromSpki,
    base64, structurePolicy, policyDigest, submissionMessage, readAccount, receiptInstruction};
})();
