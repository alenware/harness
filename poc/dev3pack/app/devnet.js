/* Devnet marketplace actions. Transaction approvals stay in the selected wallet. */
window.lawbountyDevnetReady = (async () => {
  "use strict";
  const api = await window.lawbountyEscrowReady;
  let pending = false;
  const explorer = (type, value) => "https://explorer.solana.com/" + type + "/" + encodeURIComponent(value) + "?cluster=devnet";
  const download = (name, value) => {
    const link = document.createElement("a");
    link.href = URL.createObjectURL(new Blob([JSON.stringify(value, null, 2) + "\n"], {type:"application/json"}));
    link.download = name;
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 1000);
  };
  const rawFile = async (file, max) => {
    if (!file || file.size > max) throw new Error("Select a file within the displayed size limit.");
    return new Uint8Array(await file.arrayBuffer());
  };
  const amount = (value) => {
    if (!/^\d{1,9}(\.\d{1,9})?$/.test(value)) throw new Error("Enter a positive SOL amount with up to nine decimals.");
    const [whole, fraction = ""] = value.split(".");
    const n = BigInt(whole) * 1_000_000_000n + BigInt(fraction.padEnd(9, "0"));
    if (n === 0n) throw new Error("The bounty reward must be positive.");
    return n;
  };
  const showAmount = (n) => {
    const fraction = String(n % 1_000_000_000n).padStart(9, "0").replace(/0+$/, "");
    return String(n / 1_000_000_000n) + (fraction ? "." + fraction : "");
  };
  const get = async (address, type) => {
    const data = await api.rpc.getAccountInfo(api.key(address));
    if (!data) throw new Error(type + " is not confirmed on devnet.");
    return api.readAccount(type, data);
  };
  const formMarkup = `
    <section class="wrap" aria-labelledby="devnet-title">
      <div class="card"><div class="card-b">
        <h1 id="devnet-title" tabindex="-1">LawBounty on Solana devnet</h1>
        <p>Open and fund a bounty, submit a Bend proof, register two verifier receipts, then pay the author.</p>
        <p>Use a wallet with Solana devnet signing enabled. Each transaction opens a wallet approval.</p>
        <button type="button" class="btn btn-line" data-live="connect">Connect wallet</button>
        <a class="btn btn-line" data-live-program target="_blank" rel="noopener noreferrer">Program in Explorer</a>
        <p role="status" aria-live="polite" data-live-status></p>
        <p><a data-live-tx hidden target="_blank" rel="noopener noreferrer">View transaction on devnet</a></p>
      </div></div>
      <form class="card" data-live-form="open"><div class="card-b">
        <h2>Open a bounty</h2>
        <label>Reward in devnet SOL <input name="reward" inputmode="decimal" value="0.02" required></label>
        <label>Deadline in slots from now <input name="slots" type="number" min="500" max="2000000" value="100000" required></label>
        <label>Laws digest (64 hex characters) <input name="laws" required pattern="[a-f0-9]{64}" value="b5572f8a49ee78008b4eab9535615719b0f70a1d363988584a384404a1f9cf1b"></label>
        <label>Checker digest (64 hex characters) <input name="checker" required pattern="[a-f0-9]{64}" value="2d82586b85ba5dd2a5fec3835a35b99b17057a84e022857e288a08d49517c711"></label>
        <label>First verifier public key <input name="verifierA" required></label>
        <label>Second verifier public key <input name="verifierB" required></label>
        <label>Or load a public verifier list <input name="verifierList" type="file" accept=".json"></label>
        <button class="btn btn-pink">Sign and fund bounty</button>
      </div></form>
      <form class="card" data-live-form="load"><div class="card-b">
        <h2>Bounty account</h2>
        <label>Bounty address <input name="bounty" required></label>
        <button class="btn btn-line">Read devnet account</button>
        <p data-live-state></p>
        <button type="button" class="btn btn-line" data-live="policy">Download public policy</button>
      </div></form>
      <form class="card" data-live-form="submit"><div class="card-b">
        <h2>Submit the proof</h2>
        <label>CANDIDATE.bend <input name="candidate" type="file" accept=".bend" required></label>
        <label>PROOF.bend <input name="proof" type="file" accept=".bend" required></label>
        <p>Up to 128 KiB each. Approve the public submission manifest first, then the devnet transaction.</p>
        <button class="btn btn-pink">Sign and submit proof</button>
      </div></form>
      <form class="card" data-live-form="record"><div class="card-b">
        <h2>Record two verifier receipts</h2>
        <label>Submission address <input name="submission" required></label>
        <label>Two public receipt JSON files <input name="receipts" type="file" accept=".json" multiple required></label>
        <button class="btn btn-pink">Sign and register receipts</button>
      </div></form>
      <div class="card"><div class="card-b">
        <h2>Settle the bounty</h2>
        <button type="button" class="btn btn-pink" data-live="pay">Sign payout to author</button>
        <button type="button" class="btn btn-line" data-live="refund">Sign expired bounty refund</button>
      </div></div>
    </section>`;

  function render(main, walletSession, connect, initialAddress) {
    main.innerHTML = formMarkup;
    const find = (selector) => main.querySelector(selector);
    const entry = find('[name="bounty"]');
    const submissionEntry = find('[name="submission"]');
    const statusLine = find("[data-live-status]");
    const txLink = find("[data-live-tx]");
    find("[data-live-program]").href = explorer("address", api.id.toBase58());
    function status(text, signature) {
      statusLine.textContent = text;
      if (signature) {
        txLink.href = explorer("tx", signature);
        txLink.hidden = false;
      }
    }
    const address = () => api.key(entry.value.trim()).toBase58();
    async function showBounty() {
      const bounty = await get(address(), "Bounty");
      find("[data-live-state]").textContent = bounty.state + " · " + showAmount(bounty.amount) +
        " SOL · funder " + bounty.funder + " · deadline slot " + bounty.deadline_slot;
      return bounty;
    }
    function user() {
      const session = walletSession();
      if (!session) { connect(); throw new Error("Connect a Solana wallet, then select the action again."); }
      return session;
    }
    async function run(action) {
      if (pending) return;
      pending = true;
      txLink.hidden = true;
      try { await action(); } catch (error) { status(error.message || "The operation failed."); }
      finally { pending = false; }
    }
    async function send(session, instructions) {
      const signature = await api.send(session, instructions, status);
      status("Confirmed on devnet.", signature);
    }
    function shareAddress(value) {
      history.replaceState(null, "", "#/devnet/" + value);
    }
    async function open(form) {
      const session = user();
      const funder = session.account.address;
      const values = new FormData(form);
      const verifiers = [values.get("verifierA"), values.get("verifierB")].map((x) => api.key(x.trim()).toBase58());
      if (verifiers[0] === verifiers[1]) throw new Error("Choose two distinct verifier keys.");
      const slots = Number(values.get("slots"));
      if (!Number.isInteger(slots) || slots < 500 || slots > 2000000) throw new Error("Enter a deadline of 500 to 2000000 slots.");
      const slot = await api.rpc.getSlot();
      const bounty = {bounty_id: api.hex(crypto.getRandomValues(new Uint8Array(32))), funder, verifiers,
        law_digest: values.get("laws").trim(), checker_digest: values.get("checker").trim(),
        deadline_slot: BigInt(slot + slots), amount: amount(values.get("reward").trim())};
      api.unhex(bounty.law_digest);
      api.unhex(bounty.checker_digest);
      const policy = api.structurePolicy(bounty);
      const account = api.pda("bounty", api.key(funder).toBytes(), api.unhex(bounty.bounty_id));
      await send(session, [api.ix("open", {funder, bounty: account}, {...bounty, threshold: 2,
        bounty_id: api.unhex(bounty.bounty_id), policy_digest: api.unhex(await api.policyDigest(policy)),
        law_digest: api.unhex(bounty.law_digest), checker_digest: api.unhex(bounty.checker_digest)})]);
      entry.value = account;
      shareAddress(account);
      await showBounty();
      download("bounty-policy.json", policy);
    }
    async function submit(form) {
      const session = user();
      const bounty = await showBounty();
      if (bounty.state !== "Open") throw new Error("This bounty is no longer accepting submissions.");
      const selected = new FormData(form);
      const author = session.account.address;
      const record = {author, candidate_digest: await api.hash(await rawFile(selected.get("candidate"), 131072)),
        proof_digest: await api.hash(await rawFile(selected.get("proof"), 131072))};
      const feature = session.wallet.features["solana:signMessage"];
      if (!feature?.signMessage || !session.account.chains.includes("solana:devnet")) {
        throw new Error("Connect a devnet wallet that can sign messages for the public submission manifest.");
      }
      const message = api.submissionMessage(bounty.policy_digest, record);
      status("Approve the public proof manifest in your wallet.");
      const [signed] = await feature.signMessage({account:session.account, message});
      const key = await crypto.subtle.importKey("raw", api.key(author).toBytes(), "Ed25519", false, ["verify"]);
      if (!await crypto.subtle.verify("Ed25519", key, signed.signature, message)) throw new Error("Wallet signed a different proof manifest.");
      const bountyAddress = address();
      const candidate = api.unhex(record.candidate_digest);
      const proof = api.unhex(record.proof_digest);
      const submission = api.pda("submission", api.key(bountyAddress).toBytes(), api.key(author).toBytes(), candidate, proof);
      submissionEntry.value = submission;
      if (!await api.rpc.getAccountInfo(api.key(submission))) {
        await send(session, [api.ix("submit", {author, bounty:bountyAddress, submission},
          {candidate_digest:candidate, proof_digest:proof})]);
      } else { status("Submission already exists on devnet."); }
      await get(submission, "Submission");
      download("submission.json", {author:api.spki(author), candidateDigest:record.candidate_digest,
        proofDigest:record.proof_digest, signature:api.base64(signed.signature)});
    }
    async function selectedSubmission() {
      const submission = api.key(submissionEntry.value.trim()).toBase58();
      const entry = await get(submission, "Submission");
      if (entry.bounty !== address()) throw new Error("The submission belongs to a different bounty.");
      return {submission, entry};
    }
    async function record(form) {
      const session = user();
      const bounty = await showBounty();
      const {submission, entry} = await selectedSubmission();
      const files = [...form.elements.receipts.files];
      if (files.length !== 2) throw new Error("Select two receipt files.");
      const receipts = await Promise.all(files.map(async (file) => JSON.parse(new TextDecoder().decode(await rawFile(file, 16384)))));
      const native = await api.receiptInstruction(bounty, entry, receipts);
      await send(session, [native, api.ix("record_verification", {bounty:address(), submission})]);
      await showBounty();
    }
    async function settle(refund) {
      const session = user();
      const bounty = await showBounty();
      if (refund) {
        if (bounty.funder !== session.account.address || bounty.state !== "Open" || BigInt(await api.rpc.getSlot()) < bounty.deadline_slot) {
          throw new Error("Only the funder can refund an expired unverified bounty.");
        }
        await send(session, [api.ix("refund", {bounty:address(), funder:bounty.funder})]);
      } else {
        const {submission, entry} = await selectedSubmission();
        if (bounty.state !== "Verified" || !entry.verified) throw new Error("Register the two valid receipts before payout.");
        await send(session, [api.ix("finalize_and_pay", {bounty:address(), submission, author:entry.author})]);
      }
      await showBounty();
    }
    const actions = {open, submit, record, load:async () => { await showBounty(); shareAddress(address()); status("Bounty loaded from devnet."); }};
    find('[name="verifierList"]').addEventListener("change", (event) => run(async () => {
      const data = JSON.parse(new TextDecoder().decode(await rawFile(event.target.files[0], 4096)));
      if (!Array.isArray(data.verifiers) || data.verifiers.length !== 2) throw new Error("Choose a file with two public verifier keys.");
      const keys = data.verifiers.map((value) => api.key(value).toBase58());
      if (keys[0] === keys[1]) throw new Error("The two verifier keys must be distinct.");
      find('[name="verifierA"]').value = keys[0];
      find('[name="verifierB"]').value = keys[1];
      status("Two verifier public keys loaded.");
    }));
    main.querySelectorAll("[data-live-form]").forEach((form) => form.addEventListener("submit", (event) => {
      event.preventDefault(); run(() => actions[form.dataset.liveForm](form));
    }));
    find('[data-live="connect"]').addEventListener("click", connect);
    find('[data-live="policy"]').addEventListener("click", () => run(async () => {
      const bounty = await showBounty();
      const policy = api.structurePolicy(bounty);
      if (await api.policyDigest(policy) !== bounty.policy_digest) throw new Error("The public policy does not reproduce this account's digest.");
      download("bounty-policy.json", policy);
    }));
    find('[data-live="pay"]').addEventListener("click", () => run(() => settle(false)));
    find('[data-live="refund"]').addEventListener("click", () => run(() => settle(true)));
    if (initialAddress) { entry.value = initialAddress; run(showBounty); }
  }
  return {render};
})();
