# Protected credential approval (removed 2026-12-22)

This feature is gone. This page stays so that older changelog entries, which link here, still lead
somewhere.

**What it was.** From 2026-12-17 to 2026-12-22 a chat could ask to use a saved key without ever
holding it. `request_credential` filed the request with a broker that ran outside the box
(`packages/ae_credential_broker`, an Azure Function). The owner approved or declined it there with a
passkey, and the broker made the call itself. The chat window showed the waiting request as a card
(patches `0795`, `0796`, `0797`, `0804` and `0805`).

**Why it was removed.** Decision: chose no broker over an approval step for each use because it
added daily work the owner did not want. Its first real use, sending contracts, would have needed
an approval on the owner's phone every time, and the owner already says "send" in the chat.
Tradeoff: a chat that holds a service's connector can use it without a second, off-box approval.
The broker was shut down on 2026-12-22, and the code, both chat tools (`request_credential`,
`request_credential_status`), the settings `AE_BROKER_ORIGIN` and `AE_BROKER_FILER_KEY`, and the
card were removed in the same change. The card's removal is patch `0837`.

**What to use instead.** To hand the box a key, use a secret request (`request_secret`): see
"Secret requests" in [approval-cards.md](features/approval-cards.md).

**Bringing it back.** The full design, its review history and the code are in git: read this file and
`packages/ae_credential_broker` at commit `bd16108cc`.
