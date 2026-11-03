# Provider manifest templates

Pull-on-demand, like every other directory under `templates/`: a project copies
one of these into its own `providers:` declaration and edits it, rather than
this pack shipping a registry a project reads from directly (D31).

Each file here is `runtime-pack-provider-1`, validated by
`tools/provider_manifest.py`. A template is **dormant by construction**: no
credential reference, `billing.authorised_by: null`. Registering it unchanged
adds a validated record and routes nothing — `fingerprint` and `routability`
still return `NOT_ROUTABLE_UNAUTHORISED` for it, because registration is not
authorisation (D31, D34). Activating a template is a founder decision that
edits its billing and credential fields deliberately; this directory does not
do that for anyone.

`moonshot-kimi-code.dormant.json` is retained at negligible cost to exercise
the `anthropic-compatible` seam a second time; it carries no credential, no
qualification campaign and no private source (D34).

`console-api-prepaid.dormant.json` records an Anthropic Claude API route
against a Console prepaid balance. D37 records the founder decision
to keep dormant templates when they are genuine; this template records
that route
without authorisation or credentials. Its monthly window stands for a
Console spend-limit period, while the three billing controls remain
unknown. `private_terms` lists `anthropic` and `claude` so publication scans
learn these identity terms, following the pack policy. The `subscription_key`
credential kind holds a Console API key in its own file, not a subscription;
the vocabulary has no API-key kind yet, so adding one would require a Core
change (D29, D31).
