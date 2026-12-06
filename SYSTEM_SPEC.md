# SkySakhNews stable-v12.0 — production specification

## Invariants

1. Publisher domain is not story geography.
2. Headline and article lead are independently classified.
3. Category is corrected before ranking and rechecked after formatting.
4. Absolute quality threshold is evaluated before proportional balancing.
5. Proportions are maintained over 20 visible, valid posts: 30/20/20/15/10/5.
6. No source photo means no publication; a Telegram delivery failure goes to the persistent retry queue.
7. Russian material uses extractive-first text; foreign material may use OpenRouter translation.
8. Generated title cannot strengthen modality, invent facts or change geography.
9. Every emitted post is audited again after Telegram returns `message_id`.
10. A failed post-audit triggers `deleteMessage`; deleted posts are excluded from the balance.

## Hard rejects

- history/calendar (`В этот день`, anniversaries, archive dates);
- awards, congratulations and ceremonial coverage;
- travel/lifestyle/SEO, recipes, horoscopes and clickbait service content;
- advertorial and partner promotions;
- service notices whose only purpose is returning documents/items;
- routine traffic-enforcement statistics without a casualty/event;
- forums, meetings and exhibitions without a material public decision or consequence.

## Category corrections

- Sakhalin + violence/accident/fire/fraud/hazard → `sakh_chp`;
- Sakhalin + earthquake → `sakh_quake`;
- Sakhalin infrastructure/public services → `sakh`;
- federal banking/economic indicators → `ru_eco` even when syndicated by SakhalinMedia;
- federal law/political decision → `ru_pol`;
- drones/PVO/terrorism/war threats → `ru_security`;
- foreign-state subject → `geo`, or `world_ru` for a world-media story centred on Russia;
- material without a safe stream → reject.

## Quality thresholds

```yaml
local: 70
ru_pol: 76
ru_eco: 76
ru_safety: 78
world: 80
it: 80
```

Quotas never override these thresholds.

## Verification

Production workflow compiles the full chain, runs exact screenshot/feed regressions, publishes through `publisher_v12.py`, runs `post_publish_audit_v12.py`, verifies quality/media/proportion invariants and commits state only after completion.

## Mobilization Digest — analytical editorial contract (2026-11-30)

Owner-approved standard: `mobilization-depth-v2-analytical`, implemented by commit [d6cefe8](https://github.com/skyyuriofficial-stack/SkySakhNewsBot/commit/d6cefe849b37f44ed9eab9986f7274dd65a81035) in `src/mobilization_depth.py`.

- Put the conclusion for civilians in the reserve first, followed by evidence, causal interpretation, alternative explanations and practical consequences.
- Prioritize contract recruitment, actual attrition and manpower demand; compare comparable periods and methods only. Cover Russia, the Far East and Sakhalin where source evidence permits. Separate reserve mobilization from conscription, training and voluntary contracts.
- Explain legal mechanisms and their conditional consequences; do not treat a proposal or historical reading as a currently effective law. Do not repeat old cases as new events.
- Consider conditional 7/30/90/180-day scenarios, direct and indirect warning signals, and factors that raise or reduce pressure. Do not invent numerical probability or imply that missing data means no risk.
- Preserve named, direct source links, distinguish facts from inference, and enforce the Telegram length and factual safeguards.

Handoff to editorial/repair/monitoring and mobilization-report chats: read this contract and current main before changing the digest. Do not revert to the old dry legal-only layout, duplicate published slots or restart disabled ChatGPT automations. Verify the actual next Telegram digest and its state, not just a successful CI status. [Validation run 46370364201](https://github.com/skyyuriofficial-stack/SkySakhNewsBot/actions/runs/46370364201): compilation and 19 depth tests passed, fixture render succeeded; live generation skipped because the morning slot was already published. The first actual v2 publication remains to be verified. Existing morning/evening production schedule remains unchanged.

### Scheduled reserve digest: publication delta (v3)

- The hardened scheduled entry point publishes from validated source evidence,
  not from the success or failure of a language-model request. The legacy
  editor/formatter remain available for independent runs and regression checks.
- Two regular slots remain unchanged. Compare with the last acknowledged
  Telegram publication, not a draft, preview, or failed attempt. Save recently
  shown and queued evidence, coverage, mode, body fingerprint, and Telegram text
  readback in the existing per-slot state. A dry run cannot write a cursor or send.
- Output starts with an attributable new official development, a scoped
  no-change result, or a frank incomplete-check result. An independently
  unverified practice report is labelled separately. Routine draft-law history,
  ordinary conscription and speculative numerical risk are not mandatory filler.
- Coverage is a bounded sample of the official president's publication index
  and a first-party public practice feed. It is not complete coverage of every
  Russian or regional authority. An unreadable source, unconfirmed recent
  official candidate, or missing publication baseline cannot produce a
  confident no-change result. Long-term trend reviews require comparable dated
  metrics and remain separate from this twice-daily format.

Follow-up: a partial check is a footnote, not a publication format. Each digest
adds a sourced interpretation and states what evidence would change it. Prefer
new attributable facts; otherwise retain a bounded, explicitly dated lookback
or explain a relevant rule with its text linked. Prior evidence expires after
seven days and is never represented as a new event. Distinguish an electronic
notice, a restriction decision, enforcement, and actual reserve mobilisation.
The validator rejects a source-status-only post, even when it contains valid links.

### Reserve assessment and political context

The lead grades observed signals in a seven-day sample, not the probability of
mobilization or safety in all regions. Green needs current complete coverage
and at least three observed dates; yellow is a limited signal; orange requires
a verified direct document specifically introducing material measures for
citizens in reserve; red requires a direct official declaration. Routine
annual training is not escalation, and incomplete coverage defaults to gray
unless supported recent evidence still warrants a level. Keep the basis and
its source date across slots, with no silent downgrade after a source outage.

Diplomacy, conditions, territorial concessions and public claims about objectives
are a distinct report section. Keep first-party claims attributed; selected
direct reports from named publishers may be cited as reports, never as acts.
Explain the conditional effect of implemented agreements on staffing demand.
Negotiations, territorial claims, and rhetoric alone cannot change the alert.
