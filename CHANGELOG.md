# Changelog

Notable changes only. Dates are release dates.

## 0.2.0 — unreleased

First release intended for anyone other than its author.

The package is named `personal-whatsapp-mcp`: personal because it links one
number that belongs to one person, and because it is not an official WhatsApp
or Meta product. The command is `personal-whatsapp-mcp`, and application data
lives in a `personal-whatsapp-mcp` directory under the platform's data path.

### Fixed
- Media download never worked: no store returned the original message bytes,
  so every attachment was reported as predating media support.
- The speech model stayed in memory after the first transcription. It now runs
  in a worker process that exits after a minute idle.

### Changed
- `wa_download_media` returns images and audio as MCP content and saves the file
  to disk (`path`), replacing the `media_base64` field.

### Added
- `wa_transcribe_audio`: local speech-to-text for voice notes (optional
  `[transcribe]` extra).
- Username and password sign-in for the web UI (`WA_LOGIN_USER`,
  `WA_LOGIN_PASSWORD`), with scrypt-hashed storage and attempt lockout.
- Scheduled sends: `wa_schedule_send`, `wa_list_scheduled` and
  `wa_cancel_scheduled`. They survive restarts; one more than an hour late is
  marked `missed` rather than sent.
- MCP server with 27 tools, a WhatsApp-Web-style UI, and auto-reply.
- Auto-reply in two modes: an OpenAI-compatible model, or a webhook — either
  waiting for the reply or handing the message over.
- Guardrails: context-only answering, topic allow/deny, keyword blocks checked
  before the model runs, and a fallback message.
- AI disclosure, sent once per conversation before the first automated reply.
- Active hours in an explicit timezone, with an optional out-of-hours note.
- Periodic summaries led by what is waiting on you.
- Watch rules — keywords and VIP contacts — that run with auto-reply off.
- Delivery tokens: a hand-off webhook gets a credential good for three tools,
  one chat, and a few minutes.
- Storage on SQLite, Postgres or Mongo behind one setting.

### Removed
- The Dockerfile. Nothing built or tested it, so it would have rotted, and the
  container needed a mounted volume to avoid losing a WhatsApp session that
  cannot be re-fetched. `pip install` and `python run.py` are the supported
  paths.

### Behaviour worth knowing
- **Authentication is one bearer token**, given as a header or `?k=`. Not
  needed on loopback, generated and printed when reachable from elsewhere.
  There is no OAuth: it existed, worked, and was a great deal of machinery to
  get a credential into a connector dialog that accepts a URL.
- **Log out removes everything**: it unlinks WhatsApp, deletes messages, chats
  and settings, and revokes every issued credential. History syncs once at pair
  time, so this cannot be undone by pairing again.

### Notes for anyone upgrading a pre-release install
- `send_images` is now `send_media`, and `max_image_bytes` is
  `max_media_bytes`. The old keys are still read.
- `notify.jid` no longer decides where alerts go on its own; `notify.route`
  does. A config with a number set is migrated to `route: number`.
- `webhook.prompt_template` is gone. Both backends now send the same
  instruction, edited once in `model.system_prompt`.
