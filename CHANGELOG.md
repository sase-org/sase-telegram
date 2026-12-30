# Changelog

## [0.4.42](https://github.com/sase-org/sase-telegram/compare/v0.4.41...v0.4.42) (2026-12-30)


### Features

* **formatting:** show model@effort in message titles ([0a36d9b](https://github.com/sase-org/sase-telegram/commit/0a36d9b7484f13f10ba513805969bcd6e352b642))

## [0.4.41](https://github.com/sase-org/sase-telegram/compare/v0.4.40...v0.4.41) (2026-12-30)


### Features

* **telegram:** add /capacity and allow read-only commands with [@all](https://github.com/all) ([9204318](https://github.com/sase-org/sase-telegram/commit/9204318f3d3c68766022881966a8ec6e9266ba3d))

## [0.4.40](https://github.com/sase-org/sase-telegram/compare/v0.4.39...v0.4.40) (2026-12-28)


### Documentation

* **telegram:** say that telegram.group replaces the chat variables ([eba00cf](https://github.com/sase-org/sase-telegram/commit/eba00cfbd458ebbfa67959ae122c14e5da27e194))

## [0.4.39](https://github.com/sase-org/sase-telegram/compare/v0.4.38...v0.4.39) (2026-12-27)


### Bug Fixes

* **questions:** keep open Telegram buttons across polls and copy buttons during custom replies ([3d765fe](https://github.com/sase-org/sase-telegram/commit/3d765fe271ed997a17f08f7910fd6d519cc790a6))

## [0.4.38](https://github.com/sase-org/sase-telegram/compare/v0.4.37...v0.4.38) (2026-12-27)


### Features

* **telegram:** ask before late launches and add sase telegram doctor ([18cc020](https://github.com/sase-org/sase-telegram/commit/18cc020bfd32234848a3e41bce6c79585fe26a1f))

## [0.4.37](https://github.com/sase-org/sase-telegram/compare/v0.4.36...v0.4.37) (2026-12-27)


### Features

* **telegram:** keep typed answers and copied prompts on the right machine ([6acc493](https://github.com/sase-org/sase-telegram/commit/6acc4931aac50b0120c916b60f62167160ab2fe1))
* **telegram:** route every group message to exactly one machine ([477b0d0](https://github.com/sase-org/sase-telegram/commit/477b0d0a8839328fcb922395a82a13294b2b93bb))

## [0.4.36](https://github.com/sase-org/sase-telegram/compare/v0.4.35...v0.4.36) (2026-12-27)


### Features

* **gate:** show copy buttons and tappable code on Telegram gates ([fa410e9](https://github.com/sase-org/sase-telegram/commit/fa410e9ffc0d04a986d4f36446e4238ac0a2a9ef))

## [0.4.35](https://github.com/sase-org/sase-telegram/compare/v0.4.34...v0.4.35) (2026-12-27)


### Features

* **telegram:** add the shared group's config, routing rules and token check ([c177638](https://github.com/sase-org/sase-telegram/commit/c17763819247a3c1dfb445ce088c28152d7a1370))

## [0.4.34](https://github.com/sase-org/sase-telegram/compare/v0.4.33...v0.4.34) (2026-12-21)


### Features

* **telegram:** parse bead sections with column-0 headers and subsection support ([59ec2dd](https://github.com/sase-org/sase-telegram/commit/59ec2dd9621ccc281452c7f23e3015ae6809f702))

## [0.4.33](https://github.com/sase-org/sase-telegram/compare/v0.4.32...v0.4.33) (2026-12-19)


### Bug Fixes

* **telegram:** bound receiver runtime refresh retries ([6a247eb](https://github.com/sase-org/sase-telegram/commit/6a247eb84aa91943b2e75e51841e6a5bae81a53a))

## [0.4.32](https://github.com/sase-org/sase-telegram/compare/v0.4.31...v0.4.32) (2026-11-29)


### Bug Fixes

* **telegram:** grace network_degraded notices for 120s ([171ce24](https://github.com/sase-org/sase-telegram/commit/171ce24cb8566f436d940ffac35fa94fc0726e4e))

## [0.4.31](https://github.com/sase-org/sase-telegram/compare/v0.4.30...v0.4.31) (2026-11-26)


### Features

* **questions:** add Telegram copy buttons ([c99da27](https://github.com/sase-org/sase-telegram/commit/c99da27247cf4d1625827f5e31f7978163d31bf3))

## [0.4.30](https://github.com/sase-org/sase-telegram/compare/v0.4.29...v0.4.30) (2026-11-25)


### Features

* **telegram:** collapse credential and network outages into degraded states ([ceffb63](https://github.com/sase-org/sase-telegram/commit/ceffb630b71147ced05c77cce3a271563f58d23d))


### Bug Fixes

* **ci:** repair Telegram display test seam and schedule drift checks ([6c01cbb](https://github.com/sase-org/sase-telegram/commit/6c01cbbf8d16a0ee6a480d71b505b5e081503dfb))
* **telegram:** fall back to plain text only on entity-parse errors and retry per chunk ([60a94ab](https://github.com/sase-org/sase-telegram/commit/60a94aba569c44752ed6b2d6e58ceb3e4d4ce590))
* **telegram:** resolve notification sidecar payloads ([bffd4f6](https://github.com/sase-org/sase-telegram/commit/bffd4f6cf02992125d0229c9c8cf7ee44bb15e07))
* **telegram:** resolve sidecar commit messages in attachments ([4f2939f](https://github.com/sase-org/sase-telegram/commit/4f2939fc20ab5bccfc2a0cc361672b7b49fccebd))

## [0.4.29](https://github.com/sase-org/sase-telegram/compare/v0.4.28...v0.4.29) (2026-10-11)


### Features

* **telegram:** honor per-rule telegram suppression in outbound sends ([9aca460](https://github.com/sase-org/sase-telegram/commit/9aca4604909b8c713333cea3a84daf78820df207))

## [0.4.28](https://github.com/sase-org/sase-telegram/compare/v0.4.27...v0.4.28) (2026-10-09)


### Features

* **install:** rename venv recipe to install-venv with private install alias ([7f5a4b1](https://github.com/sase-org/sase-telegram/commit/7f5a4b17f379eb86b75110b123870d488a16d077))

## [0.4.27](https://github.com/sase-org/sase-telegram/compare/v0.4.26...v0.4.27) (2026-10-08)


### Features

* **telegram:** decision recovery with receipt provenance, stale grace, settlement and sheet budget ([db624d3](https://github.com/sase-org/sase-telegram/commit/db624d37fed28467300812b52e4ea4e2b1c85383))

## [0.4.26](https://github.com/sase-org/sase-telegram/compare/v0.4.25...v0.4.26) (2026-10-08)


### Features

* **telegram:** decision sheet, live keyboard, and settle receipt ([70701a0](https://github.com/sase-org/sase-telegram/commit/70701a0155bb4c7504ca054bf88dd582812256d0))
* **telegram:** submit selected options, recover stale reviews, truthful receipts ([4073408](https://github.com/sase-org/sase-telegram/commit/4073408999e97eb268d859027520b43718424326))

## [0.4.25](https://github.com/sase-org/sase-telegram/compare/v0.4.24...v0.4.25) (2026-10-08)


### Features

* **telegram:** render wait follow suffixes on agent tokens ([15ccce3](https://github.com/sase-org/sase-telegram/commit/15ccce3857d6802b2fe9a57e4e4d4df846dd4bf1))

## [0.4.24](https://github.com/sase-org/sase-telegram/compare/v0.4.23...v0.4.24) (2026-10-01)


### Features

* **telegram:** add audio delivery with ID3 metadata and oversize note ([8cb6728](https://github.com/sase-org/sase-telegram/commit/8cb672899fb8400b5439559e14635e15291a8b84))

## [0.4.23](https://github.com/sase-org/sase-telegram/compare/v0.4.22...v0.4.23) (2026-09-28)


### Features

* **receiver:** run inbound housekeeping in service-host receiver with adaptive polling ([f06ef98](https://github.com/sase-org/sase-telegram/commit/f06ef988555d56536d649bc9d69ce65fd979ee1f))

## [0.4.22](https://github.com/sase-org/sase-telegram/compare/v0.4.21...v0.4.22) (2026-09-27)


### Features

* Add new /usage slash commaand ([c386148](https://github.com/sase-org/sase-telegram/commit/c386148f59b88cadb30ee009ca24e3a6b806678c))


### Bug Fixes

* **usage:** finish Telegram /usage refresh flow, ordering, and headline gaps ([4db22de](https://github.com/sase-org/sase-telegram/commit/4db22de1ae689e24cb0b23c33c8833e5d89cf8da))

## [0.4.21](https://github.com/sase-org/sase-telegram/compare/v0.4.20...v0.4.21) (2026-09-27)


### Bug Fixes

* **turn-rename:** reword require_tool_run refusal from agent shell to SASE agent ([111d0c7](https://github.com/sase-org/sase-telegram/commit/111d0c74e71d8b488b7801f31afc291f1812d9b6))

## [0.4.20](https://github.com/sase-org/sase-telegram/compare/v0.4.19...v0.4.20) (2026-09-25)


### Features

* **telegram:** adopt project tags for inbound reads and copy-text buttons ([aff9a23](https://github.com/sase-org/sase-telegram/commit/aff9a23e85f7fa080426d1cf20063905c1124a46))
* **telegram:** cut /show over to agent-session APIs ([5daae9d](https://github.com/sase-org/sase-telegram/commit/5daae9d0639daf994db2a894aac64b3051c603af))
* **tool:** add check catalog and recipe guard ([5b7f583](https://github.com/sase-org/sase-telegram/commit/5b7f5834e6b8d317dbdefb138ac2b2a8179010c8))


### Bug Fixes

* **ci:** route sase through a uv overrides file to the local checkout ([1bee68f](https://github.com/sase-org/sase-telegram/commit/1bee68f43e9db6795726ee5c4aed7497bdb93b6e))
* Give the service-host Telegram receiver its bot identity and fail closed without it ([76431fc](https://github.com/sase-org/sase-telegram/commit/76431fc2efa5e7d895130d57a93aa5646718c879))
* **receiver:** stop consulting the service_host flag in the rearm check ([f99521c](https://github.com/sase-org/sase-telegram/commit/f99521c8e285bf16133db2ca67cbed0ad2dd52c6))
* **telegram:** retry credential loss with EX_TEMPFAIL instead of clean exit ([fbe6d1a](https://github.com/sase-org/sase-telegram/commit/fbe6d1acc46eeb6e27c8f0dcd0e7d3fa59b7e160))

## [0.4.19](https://github.com/sase-org/sase-telegram/compare/v0.4.18...v0.4.19) (2026-09-20)


### Documentation

* **inbound:** document real receiver stop procedure, upgrade caveat and chat authentication ([4d20559](https://github.com/sase-org/sase-telegram/commit/4d20559691a408d5c1908b59c7344daaca65be38))

## [0.4.18](https://github.com/sase-org/sase-telegram/compare/v0.4.17...v0.4.18) (2026-09-19)


### Bug Fixes

* **receiver:** re-exec when the installed runtime generation changes ([95354bc](https://github.com/sase-org/sase-telegram/commit/95354bc1c53c04e313962b2c0fa7b84eedd38682))

## [0.4.17](https://github.com/sase-org/sase-telegram/compare/v0.4.16...v0.4.17) (2026-09-18)


### Features

* **receiver:** register service-host proc ([2f76876](https://github.com/sase-org/sase-telegram/commit/2f768762d2aba05cafa52ba7a7ec96d71a4342d9))

## [0.4.16](https://github.com/sase-org/sase-telegram/compare/v0.4.15...v0.4.16) (2026-09-16)


### Bug Fixes

* **telegram:** authenticate inbound updates and pre-reject TTY-only gate options ([24900c0](https://github.com/sase-org/sase-telegram/commit/24900c02de4e76e91f7b35fb8f4a3851e97ed4a8))

## [0.4.15](https://github.com/sase-org/sase-telegram/compare/v0.4.14...v0.4.15) (2026-09-16)


### Features

* **telegram:** add canonical job entrypoints ([ab9d985](https://github.com/sase-org/sase-telegram/commit/ab9d985d29927872e69ca487bf7c7b902d62c22a))


### Documentation

* use sase tui launch command ([35e81c6](https://github.com/sase-org/sase-telegram/commit/35e81c6074ff26e4f92abe79a461fb89f5387758))

## [0.4.14](https://github.com/sase-org/sase-telegram/compare/v0.4.13...v0.4.14) (2026-09-14)


### Features

* **telegram:** acknowledge callback queries before durable gate submission ([90815d2](https://github.com/sase-org/sase-telegram/commit/90815d20c1b5223df24e244aa58701a54b125643))

## [0.4.13](https://github.com/sase-org/sase-telegram/compare/v0.4.12...v0.4.13) (2026-09-14)


### Bug Fixes

* **receiver:** anchor telegram proc executables ([8586f91](https://github.com/sase-org/sase-telegram/commit/8586f9159ef4577c795e8f3f386879f709e56d11))
* **receiver:** preserve telegram retry notifications ([4a7b9f0](https://github.com/sase-org/sase-telegram/commit/4a7b9f06a540e895188ed61ce9627d9cf6c6af1a))

## [0.4.12](https://github.com/sase-org/sase-telegram/compare/v0.4.11...v0.4.12) (2026-09-14)


### Features

* **inbound:** replace polling gap with a supervised long-poll receiver ([829e738](https://github.com/sase-org/sase-telegram/commit/829e73801ba60f0ac8611c30aa8f0c97a95c5e56))

## [0.4.11](https://github.com/sase-org/sase-telegram/compare/v0.4.10...v0.4.11) (2026-09-14)


### Features

* **gate,inbound:** submit Telegram gate answers through the shared supervised proc ([c34432c](https://github.com/sase-org/sase-telegram/commit/c34432cac2dcf8fb27a8139c877446350607b89b))

## [0.4.10](https://github.com/sase-org/sase-telegram/compare/v0.4.9...v0.4.10) (2026-09-07)


### Features

* move Telegram to the shared pending-action API (sase-x7.4) ([072f998](https://github.com/sase-org/sase-telegram/commit/072f99841701e6fdf3ad7654656fe43244d7cb65))


### Bug Fixes

* **gates:** settle gate shells answered from Telegram ([b37eb45](https://github.com/sase-org/sase-telegram/commit/b37eb45a8c2cb5829f54c05812e896b24266e4c5))

## [0.4.9](https://github.com/sase-org/sase-telegram/compare/v0.4.8...v0.4.9) (2026-08-22)


### Bug Fixes

* **tests:** drop EpicResume generic-form coverage after gate removal ([77be34d](https://github.com/sase-org/sase-telegram/commit/77be34d83a5c745a7d054c81569e9df22a15abfe))

## [0.4.8](https://github.com/sase-org/sase-telegram/compare/v0.4.7...v0.4.8) (2026-08-21)


### Features

* **beads:** render flag sections in Telegram ([0bda964](https://github.com/sase-org/sase-telegram/commit/0bda96492d6efec470a5ac76f3f03cf302e89805))


### Bug Fixes

* **tests:** build the flag_triage test gate through its real factory ([62ddbda](https://github.com/sase-org/sase-telegram/commit/62ddbdad1297a0036ed43f46e7f56ce37c1c9acf))

## [0.4.7](https://github.com/sase-org/sase-telegram/compare/v0.4.6...v0.4.7) (2026-08-08)


### Features

* add declared-input step flow for gate options ([afa933b](https://github.com/sase-org/sase-telegram/commit/afa933b2ac74aef579de3b1517df005f8a665355))
* show Patch terminology in Telegram integration ([3c4f20d](https://github.com/sase-org/sase-telegram/commit/3c4f20d7dd1ee333bb5cb2fce4e53802bfb486e5))


### Bug Fixes

* **bead:** fail closed on project discovery errors ([89e73d0](https://github.com/sase-org/sase-telegram/commit/89e73d054fddc4776260347e611ebbebff8c425a))
* **bead:** parse the JSON list contract and enumerate enabled projects only ([19167fb](https://github.com/sase-org/sase-telegram/commit/19167fbd1ed7a678bb5d29dbcce4b3095603069c))

## [0.4.6](https://github.com/sase-org/sase-telegram/compare/v0.4.5...v0.4.6) (2026-08-01)


### Features

* **notifications:** deliver resurfaced notifications ([c9c9af6](https://github.com/sase-org/sase-telegram/commit/c9c9af6daca4595599635a953be1e200b5cda1b7))

## [0.4.5](https://github.com/sase-org/sase-telegram/compare/v0.4.4...v0.4.5) (2026-07-31)


### Features

* add optional-feedback button to Telegram gate keyboards ([0e73e3a](https://github.com/sase-org/sase-telegram/commit/0e73e3a926605a94a60a74b0ed4d1b85dfcee5f1))

## [0.4.4](https://github.com/sase-org/sase-telegram/compare/v0.4.3...v0.4.4) (2026-07-31)


### Features

* drive Telegram gates from adapter registry ([c3e6d16](https://github.com/sase-org/sase-telegram/commit/c3e6d16ab342de959478f2e894ad105b56ba688e))

## [0.4.3](https://github.com/sase-org/sase-telegram/compare/v0.4.2...v0.4.3) (2026-07-30)


### Features

* render structured output variables ([72114b0](https://github.com/sase-org/sase-telegram/commit/72114b0b213eb8ae7da636601ba35a2d1f4010b7))

## [0.4.2](https://github.com/sase-org/sase-telegram/compare/v0.4.1...v0.4.2) (2026-07-28)


### Bug Fixes

* include queued agents in Telegram list status ([fa52259](https://github.com/sase-org/sase-telegram/commit/fa522590d7999a1c595ad2d26cc713b2db29387a))

## [0.4.1](https://github.com/sase-org/sase-telegram/compare/v0.4.0...v0.4.1) (2026-07-25)


### Features

* add Telegram agent kinship views ([01672dd](https://github.com/sase-org/sase-telegram/commit/01672dd1712d00fc7c85db8b3cdd21ffc8552b27))
* show phase sizes in Telegram epic reviews (sase-8b.3) ([2fd4daa](https://github.com/sase-org/sase-telegram/commit/2fd4daa5c55b931ad78089abdaf7f1fd10d67ab9))


### Bug Fixes

* harden Telegram kill callbacks (sase-7t.4) ([5f76632](https://github.com/sase-org/sase-telegram/commit/5f7663214868fde3f47c82de03a8627633a9bd6c))
* migrate launch prompts to identity directives ([bfb2a79](https://github.com/sase-org/sase-telegram/commit/bfb2a79b901353670efa16df41e8b82bc3c845da))

## [0.4.0](https://github.com/sase-org/sase-telegram/compare/v0.3.0...v0.4.0) (2026-07-18)


### ⚠ BREAKING CHANGES

* Legacy per-kind gate callbacks and plan preset compatibility are removed in favor of v2 gate bundles.
* Telegram plan approvals no longer support the Legend action.

### Features

* add configurable Telegram slash commands (sase-6f.2) ([e2527d0](https://github.com/sase-org/sase-telegram/commit/e2527d0e30ddb345d79e474c614b405aaadb596a))
* add fork copy buttons to plan confirmations ([d6aff49](https://github.com/sase-org/sase-telegram/commit/d6aff498342747da027b9b3579103c23dcf6e024))
* enrich Telegram agent list views ([03794a4](https://github.com/sase-org/sase-telegram/commit/03794a4a8cf37aecc2d45f736130dfa64643444e))
* remove Telegram Legend plan action ([820816a](https://github.com/sase-org/sase-telegram/commit/820816a115dec824d0c05f11e8ba9d2a5efb5177))
* render output variables in completion messages ([48a0ae1](https://github.com/sase-org/sase-telegram/commit/48a0ae1ee4426395d182addb763c44364cf352b8))
* show epic phase counts in review headings ([8a4ae36](https://github.com/sase-org/sase-telegram/commit/8a4ae368eacaa730ccbda676e29c50a825c58ac6))
* show plan frontmatter properties in approvals ([c6d1f33](https://github.com/sase-org/sase-telegram/commit/c6d1f3320fb1c4de887a4f5b0bef222ccf161342))
* support command-backed plan approval gates (sase-6e.6) ([5f01e5d](https://github.com/sase-org/sase-telegram/commit/5f01e5db1dd7e444b9970cfc17670eed92e7074b))
* support command-backed Telegram questions (sase-6e.5) ([848a609](https://github.com/sase-org/sase-telegram/commit/848a609da82dad3e5b5115a73998d7d251b1ede2))
* support custom Telegram notification gates (sase-6i.6) ([1437771](https://github.com/sase-org/sase-telegram/commit/14377710cbe75b95b13693a0742a7dd5dc4789db))
* support neutral launch approval gates (sase-6e.4) ([424bbff](https://github.com/sase-org/sase-telegram/commit/424bbff50a1693bdce5fafa489cd60adb4ba0dfb))
* unify Telegram gate keyboards (sase-6p.6) ([f902f16](https://github.com/sase-org/sase-telegram/commit/f902f1685871f3bd5be92253b57bb7df82b3ba9d))


### Bug Fixes

* deduplicate workflow completion media variants ([5ed48ee](https://github.com/sase-org/sase-telegram/commit/5ed48ee083233ea7c2dde74496654245402c79b7))
* filter Telegram bead picker to active statuses ([6257eee](https://github.com/sase-org/sase-telegram/commit/6257eee012bfbbfced5379d5af1b7d9e1ca016ed))
* handle epic gates without tale defaults ([7497004](https://github.com/sase-org/sase-telegram/commit/749700483215005f61e2c0ea1abe7e3ce54b786a))
* preserve descriptive plan PDF filenames ([f482a50](https://github.com/sase-org/sase-telegram/commit/f482a501cafae3647ef582dea50542edae78fc8f))
* prioritize custom Telegram commands ([7b902c7](https://github.com/sase-org/sase-telegram/commit/7b902c773177e6b6a30a98d6794c69c9a34f8f75))


### Documentation

* clarify Telegram ChangeSpec wording ([14f3c19](https://github.com/sase-org/sase-telegram/commit/14f3c196b64a8ca9efc04a98cfa1d18f3190910a))

## [0.3.0](https://github.com/sase-org/sase-telegram/compare/v0.2.3...v0.3.0) (2026-07-07)


### ⚠ BREAKING CHANGES

* Telegram `/update` formatting no longer handles the retired `config_missing_command` or `workspace_resolution_failed` launch states from older SASE chat install workers.

### Features

* humanize project refs in Telegram surfaces ([4f66b03](https://github.com/sase-org/sase-telegram/commit/4f66b03642a78ccf73c321180d8045116dd876a7))
* route completion media attachments ([7dcec6c](https://github.com/sase-org/sase-telegram/commit/7dcec6c0a90084cff545f762ea97459d6e5fba73))
* route launch preview PDFs to dedicated renderer ([b858374](https://github.com/sase-org/sase-telegram/commit/b85837421ccf573e79c9e748c7044068c33510c0))
* use built-in SASE update worker ([15eed42](https://github.com/sase-org/sase-telegram/commit/15eed42779fbd95d4a27a0990126c904038015b4))


### Bug Fixes

* preserve Telegram commands with stale launch feedback ([a4a1666](https://github.com/sase-org/sase-telegram/commit/a4a1666ea9fa79e9fb92dc26ca36be43aeff0f96))
* resolve sharded launch metadata ([e92c786](https://github.com/sase-org/sase-telegram/commit/e92c78626a049f3d3b640b6798ce45ddf089efc6))
* use project display names in Telegram surfaces ([e90260b](https://github.com/sase-org/sase-telegram/commit/e90260b9c1b28cb561abf6f206436a7800a78deb))

## [0.2.3](https://github.com/sase-org/sase-telegram/compare/v0.2.2...v0.2.3) (2026-07-06)


### Features

* support LaunchApproval actions in Telegram ([887c10a](https://github.com/sase-org/sase-telegram/commit/887c10a9bbc87a967a5a96bfb388bc3b4efdbc7f))


### Bug Fixes

* add MIT LICENSE file and bundle it in wheels ([01ecd97](https://github.com/sase-org/sase-telegram/commit/01ecd979bea5842d5624d160d00affeb2d13aefd))

## [0.2.2](https://github.com/sase-org/sase-telegram/compare/v0.2.1...v0.2.2) (2026-07-04)


### Bug Fixes

* support telegram bot token fallback sources ([2028275](https://github.com/sase-org/sase-telegram/commit/2028275f8e64403f32f400623e7fc8f39297a8e0))

## [0.2.1](https://github.com/sase-org/sase-telegram/compare/v0.2.0...v0.2.1) (2026-07-03)


### Features

* gate telegram chops behind ~/.sase/telegram_is_enabled flag ([43c2a74](https://github.com/sase-org/sase-telegram/commit/43c2a741f9353718e2cd0c43dd01b700a43d2b16))

## [0.2.0](https://github.com/sase-org/sase-telegram/compare/v0.1.4...v0.2.0) (2026-07-02)


### ⚠ BREAKING CHANGES

* Telegram outbound delivery no longer waits for SASE TUI idle/activity state before sending pending notifications.

### Features

* send Telegram outbound notifications without idle gate ([17ef088](https://github.com/sase-org/sase-telegram/commit/17ef0885aeb6542a995dd5d3d55bb13268a78484))


### Documentation

* rewrite Installation section around the SASE Updates tab ([86331f5](https://github.com/sase-org/sase-telegram/commit/86331f52bf0d2a4205c988926153076268c4929a))

## [0.1.4](https://github.com/sase-org/sase-telegram/compare/v0.1.3...v0.1.4) (2026-06-26)


### Features

* dismiss stale plan keyboards via shared action store ([e8e11d2](https://github.com/sase-org/sase-telegram/commit/e8e11d2bd9dad05bd541b17b756c7f54e3abaf6a))
* support sequential Telegram questions ([2fee66e](https://github.com/sase-org/sase-telegram/commit/2fee66ee836e540e6ed979a6943c2aa61d2d6969))


### Documentation

* add tiny field note ([58b1a60](https://github.com/sase-org/sase-telegram/commit/58b1a60ba434c63be4b66be51be39836988f7782))

## [0.1.3](https://github.com/sase-org/sase-telegram/compare/v0.1.2...v0.1.3) (2026-06-23)


### Features

* **inbound:** copy `#fork:<name>` without redundant `%w:<name>` ([b6288f9](https://github.com/sase-org/sase-telegram/commit/b6288f91d66e2af0cc8bb20ee04018c9567e8693))


### Documentation

* update multi-model fanout examples ([535273b](https://github.com/sase-org/sase-telegram/commit/535273bffb9e54c9283e889fbaefd5fbf4db0d88))

## [0.1.2](https://github.com/sase-org/sase-telegram/compare/v0.1.1...v0.1.2) (2026-06-18)


### Features

* show planner runtime in plan review messages ([5cfc480](https://github.com/sase-org/sase-telegram/commit/5cfc48094f7d314f5174673a309a7b998d0fbf8f))


### Bug Fixes

* keep Telegram launch notifications best-effort ([74bdd1d](https://github.com/sase-org/sase-telegram/commit/74bdd1d7feb02d11fe89fee37407f4a3109325af))
* kill agent after plain Telegram plan rejection ([36b2d25](https://github.com/sase-org/sase-telegram/commit/36b2d257d87f567b5e7fcc77e8c52ad8ed511ffe))

## [0.1.1](https://github.com/sase-org/sase-telegram/compare/v0.1.0...v0.1.1) (2026-06-13)


### Documentation

* add PyPI version badge ([33a3afe](https://github.com/sase-org/sase-telegram/commit/33a3afefc07064c53282b0727c676f937efd2358))

## 0.1.0 (2026-06-09)


### Features

* Add .list dot command to show all running agents ([7a5dd2e](https://github.com/sase-org/sase-telegram/commit/7a5dd2e1421488bbbf5c7d032ef999c2cb340dea))
* Add .listx dot command to show done but not dismissed agents ([14fbdf2](https://github.com/sase-org/sase-telegram/commit/14fbdf285afb178e2e873782f916650e0de31ec5))
* Add /kill slash command to terminate agents by name ([be3a95c](https://github.com/sase-org/sase-telegram/commit/be3a95cb43c26f8407d8aa7f158208b6228b4d0d))
* Add /resume slash command to list resumable agents with copy buttons ([4d152cb](https://github.com/sase-org/sase-telegram/commit/4d152cb5f50b667de5d963b5ffe714b626734504))
* Add agent descriptions to /kill and /resume inline keyboards ([e15eb5a](https://github.com/sase-org/sase-telegram/commit/e15eb5a7653ae9f4cc742187afd64288f9a245ad))
* Add agent name to plan notifications ([b501008](https://github.com/sase-org/sase-telegram/commit/b501008f7de04277960fcf2c5d135c5f67e3b4c3))
* Add agent response as spoiler text in Telegram chat file notifications ([8413b51](https://github.com/sase-org/sase-telegram/commit/8413b512790c7371d337a90e18a0e52307ab150a))
* Add callback-based Retry button for long prompts in kill confirmation ([85e9f59](https://github.com/sase-org/sase-telegram/commit/85e9f59212968b459acc2b12a9c6d263522c038a))
* Add checkbox to Telegram approve button ([9dcfdc1](https://github.com/sase-org/sase-telegram/commit/9dcfdc1310ec56150fa755f5a8273f50996f0e38))
* Add Commit button to Telegram plan approval messages ([88be5e8](https://github.com/sase-org/sase-telegram/commit/88be5e8633a6328cd9bff5f3fde54de6af7fd3dc))
* Add commit message section to telegram PDF output ([7a94f2a](https://github.com/sase-org/sase-telegram/commit/7a94f2a9c41af8865b3edc56f4afdb1c148c8d63))
* Add conditional Epic button to Telegram plan approval inline keyboard (sase-w0d2.4) ([b58a02b](https://github.com/sase-org/sase-telegram/commit/b58a02b2fd7498bc7c69a0395c2d4694e34ca88a))
* Add confirmation replies for two-step feedback/custom answer flows ([1b1402a](https://github.com/sase-org/sase-telegram/commit/1b1402a41d3590cae3c5b7d51a67eb5baa9ee344))
* Add diagnostic logging to outbound script for debugging spurious sends ([593a50f](https://github.com/sase-org/sase-telegram/commit/593a50f88f2bc1b7ef2d86957360c22606303dc1))
* Add Epic inline keyboard button for plan approval ([14c689b](https://github.com/sase-org/sase-telegram/commit/14c689b435067ce0c1f5cddb96de1f02a1386398))
* Add expandable blockquotes for long content (Bot API 7.4+) ([88f929e](https://github.com/sase-org/sase-telegram/commit/88f929e1db02bf01da3a70a564144efe741d58f9))
* Add image support. ([1ceaf47](https://github.com/sase-org/sase-telegram/commit/1ceaf470267accd40945bb574d46ffd9c8450311))
* Add inline Telegram delivery for generated image notifications ([7cfa15a](https://github.com/sase-org/sase-telegram/commit/7cfa15a56c2bd7e4fe91298987dea5dfb64f7833))
* Add Kill button to agent launch messages ([5e1e0ca](https://github.com/sase-org/sase-telegram/commit/5e1e0ca798ad84f63ad2b45bca66a5ab364af7b4))
* Add large content truncation and integration tests (Phase 5) ([9da03fb](https://github.com/sase-org/sase-telegram/commit/9da03fb86f06745741673a29fa4e3c7861d4463a))
* add legend plan approval action ([e82111a](https://github.com/sase-org/sase-telegram/commit/e82111a4f2a4b2d04460ad12d5bc812e7b7b11e5))
* Add logging and rate-limit slash command registration ([446c577](https://github.com/sase-org/sase-telegram/commit/446c57749bcdd5fd465e3f25e1a2e6a3d671e0eb))
* Add plan feedback support to Telegram integration ([2622480](https://github.com/sase-org/sase-telegram/commit/262248083fc0810e7ea7fc06d549c91d4d52aae1))
* Add Resume copy button to workflow completion Telegram messages ([ce533c1](https://github.com/sase-org/sase-telegram/commit/ce533c1c48b7ec95bf808e38cb74aa87f3a3767b))
* add Retry button to Telegram agent launch keyboard ([927a16f](https://github.com/sase-org/sase-telegram/commit/927a16fbdc4a404be2cbbb96f31ef8e96ad94901))
* add Telegram changes command ([f558c62](https://github.com/sase-org/sase-telegram/commit/f558c629c182bb68691b3b30e191108a0c8d3ddc))
* add Telegram install command ([da1193a](https://github.com/sase-org/sase-telegram/commit/da1193a4439af76668c986574acb30359a12fd14))
* Add Wait copy button to agent launch messages ([8f1b3f2](https://github.com/sase-org/sase-telegram/commit/8f1b3f20d904947dcfcb79f3aa9420914a7885d9))
* allow disabling Telegram agent launches ([e2f0c94](https://github.com/sase-org/sase-telegram/commit/e2f0c94f10e2ec1474a6d9cefbd87d8618bf1873))
* Always attach plan PDF in approval messages ([39b2550](https://github.com/sase-org/sase-telegram/commit/39b25500da3826ebb0ec5455a5d031d351b35dc0))
* Always show Epic button for plan notifications ([a35b8c1](https://github.com/sase-org/sase-telegram/commit/a35b8c1a01a1b51d2033f13c6ae053512b6a8f3e))
* Auto-name telegram-originated agents and show name in completion messages ([33351e6](https://github.com/sase-org/sase-telegram/commit/33351e6d44790884ec3b12e1780b2cb43c304e76))
* **bead:** /bead with no args shows inline-keyboard picker of open beads ([5658161](https://github.com/sase-org/sase-telegram/commit/5658161d32a79ae89460651996f43e7201a5cd52))
* **bead:** resolve project context for /bead from VCS tags / env ([f266d0f](https://github.com/sase-org/sase-telegram/commit/f266d0fe164ae4233c2001b93777ab83ce8072df))
* Better markdown formatting ([0ee3b6b](https://github.com/sase-org/sase-telegram/commit/0ee3b6b4987bc6fc89734effa703d403ac459655))
* Change Telegram commands from slash to dot prefix for easier mobile typing ([c24e97b](https://github.com/sase-org/sase-telegram/commit/c24e97bba8479704e6d48f351c5174f9f4d91dd2))
* deliver generated PDFs as Telegram attachments (sase-1j.4) ([7b0fcbd](https://github.com/sase-org/sase-telegram/commit/7b0fcbd66ff0c08a2f98daa47504570f7f1a7f2c))
* Detect research files in agent diffs and send as separate PDFs ([19c6114](https://github.com/sase-org/sase-telegram/commit/19c611499f40e9531f39512db783b4607614a0be))
* Dismiss plan buttons if user approves in TUI ([f50e079](https://github.com/sase-org/sase-telegram/commit/f50e079d0ff089783dae0730364114b0cdc3c3a0))
* Display agent prompt in workflow-complete Telegram messages ([da837fe](https://github.com/sase-org/sase-telegram/commit/da837feb4eb386d66b4a97dfb6ffdfd521df5a6a))
* Display PR URL in agent completion Telegram message ([099db0e](https://github.com/sase-org/sase-telegram/commit/099db0ef91705cd21cf4df430f6616e55b7e398d))
* Embed agent diff into response PDF instead of separate attachment ([c2e9ecb](https://github.com/sase-org/sase-telegram/commit/c2e9ecb3b6754e7d281d674af8f1706732dbdcb9))
* Filter silent notifications from Telegram outbound ([2a19416](https://github.com/sase-org/sase-telegram/commit/2a1941683af48075fe37f6e846f59251542945f1))
* group Telegram agent list by status ([7581aed](https://github.com/sase-org/sase-telegram/commit/7581aed9410c369b3e30cb9a24a518fcfb5f5b8e))
* Implement inbound Telegram message handling (Phase 4) ([f4ed511](https://github.com/sase-org/sase-telegram/commit/f4ed511528e4a3a8fbd5a661d9984489b51171a0))
* Implement outbound Telegram notification sending (Phase 3) ([ce0dfd2](https://github.com/sase-org/sase-telegram/commit/ce0dfd27ae1928f117a98892ef6f151cc41a103e))
* Improve .list dot command with HTML formatting, spacing, and prompt snippets ([3f1567c](https://github.com/sase-org/sase-telegram/commit/3f1567c9fbdbec2f91bd5f061e3c0e71f01e72da))
* Improve agent name display in Telegram notifications ([27353c7](https://github.com/sase-org/sase-telegram/commit/27353c7d0b79d1b34212ad6cb1a85b5a6530527e))
* **inbound:** add /bead slash command ([35cbfc7](https://github.com/sase-org/sase-telegram/commit/35cbfc7235174d5d4e62b3edb97a196e0e259f96))
* **inbound:** remove /listx slash command ([4ae6706](https://github.com/sase-org/sase-telegram/commit/4ae670686fa1c3d1942c7a9ba57eb51a15454c97))
* Launch sase agents from Telegram text messages ([69fcd54](https://github.com/sase-org/sase-telegram/commit/69fcd54c7f010f11c0d4f108c4e624b832a088fb))
* Make agent name stand out in Telegram launch/complete messages ([316436d](https://github.com/sase-org/sase-telegram/commit/316436d11e65f9034f5e2f0fad3ed4128a79f9de))
* Migrate telegram dot commands to slash commands ([ab6e86e](https://github.com/sase-org/sase-telegram/commit/ab6e86e9a60771b814879f3af8522dc4dace020d))
* per-conversation awaiting-feedback state for Telegram (sase-x.4) ([b4d1f9a](https://github.com/sase-org/sase-telegram/commit/b4d1f9a668d0a220d65c882484ff16aaacbe6d04))
* prefer .sase project spec extension with legacy .gp fallback (sase-33.5b) (sase-33) ([4b7d1ac](https://github.com/sase-org/sase-telegram/commit/4b7d1accc6d5daea06823a29260aba7ffffd9fac))
* Read inactive threshold from sase config ace.inactive_seconds ([540b895](https://github.com/sase-org/sase-telegram/commit/540b89547a67b7786e837a454d755b8fc409351c))
* Reconstruct backtick code markers from Telegram entities ([8ee86e7](https://github.com/sase-org/sase-telegram/commit/8ee86e748adb8a5f01db40573c484ce4a30c9b55))
* Remove spoiler message from telegram outbound notifications ([da4e0f8](https://github.com/sase-org/sase-telegram/commit/da4e0f8d260f04286c70d14d2a989f09c7fa5c01))
* rename plan run option to quest ([3422fff](https://github.com/sase-org/sase-telegram/commit/3422fff7a253849af7c0f848b2d4dfea9505107f))
* rename Telegram install command to update ([6701556](https://github.com/sase-org/sase-telegram/commit/6701556364ed6cd4ee28dcf3aa3edf89dc884265))
* rename telegram plan approval button to tale ([a3d2fa6](https://github.com/sase-org/sase-telegram/commit/a3d2fa69562235f39db40c0599f600f9b8d58bfb))
* rename Telegram resume actions to fork ([37e19c3](https://github.com/sase-org/sase-telegram/commit/37e19c3d0fc15b2d8b448a1200f2609cdc6cad88))
* Rename to sase-telegram ([8735e75](https://github.com/sase-org/sase-telegram/commit/8735e758e35951da49215b5260e1cb66d1777a77))
* render bead metadata in completion messages ([096c212](https://github.com/sase-org/sase-telegram/commit/096c212316694a648831b38d8463f5d78a22861f))
* Replace Telegram "📦 Commit" button with "🚀 Run" ([5639ff1](https://github.com/sase-org/sase-telegram/commit/5639ff1442f85974edece083d75d605ad8e455be))
* Send response-only chat file attachments in telegram notifications ([ada8b50](https://github.com/sase-org/sase-telegram/commit/ada8b50aa9ef732d6919e83d7f09c4d2108dc40e))
* Send Telegram notifications immediately when TUI is not running ([ff62832](https://github.com/sase-org/sase-telegram/commit/ff628328bec3300fd6b0bcac699f88cc9abb5e75))
* send Telegram update completion messages ([32fd6a1](https://github.com/sase-org/sase-telegram/commit/32fd6a1e5a300554c7ca04d3325956ab9cfdaf5f))
* show agent runtime in workflow completions ([81f8ed2](https://github.com/sase-org/sase-telegram/commit/81f8ed21ba2d6e52edc1c47b3dfd0d3df71e42aa))
* Show LLM provider/model label in plan review Telegram messages ([527716d](https://github.com/sase-org/sase-telegram/commit/527716d2cb6b3481b3ebb9899a9b09da378b46c3))
* Show provider/model label in Telegram agent notifications ([c668053](https://github.com/sase-org/sase-telegram/commit/c668053c5318feba3696ad26d163ebf3f23dfb1b))
* Style agent launch notification with MarkdownV2 bold header and emoji ([657b4cb](https://github.com/sase-org/sase-telegram/commit/657b4cbd2ae4524b965168e1a7a1cc0d78a4924d))
* summarize Telegram chop output (sase-36.4) ([565633f](https://github.com/sase-org/sase-telegram/commit/565633fa426e43f669f25a5c12657d570bd99b69))
* Support multi-model directive in Telegram agent launches ([e358824](https://github.com/sase-org/sase-telegram/commit/e358824d4b8e320356351bd5f2f6e06e5893a119))
* support Telegram image albums ([e6a67c6](https://github.com/sase-org/sase-telegram/commit/e6a67c6d0bfa6f208aa92ac73c46c82444eba2c7))
* trim /resume to running agents only ([8731219](https://github.com/sase-org/sase-telegram/commit/873121910c63ba720a603a7df59efd5af1989267))
* Use #resume:@&lt;name&gt; when agent has #pr in prompt ([f961d4b](https://github.com/sase-org/sase-telegram/commit/f961d4b54c36853c35b170794cf2ac7663cd42d3))
* Use branch name instead of project name in resume button ([43b6d08](https://github.com/sase-org/sase-telegram/commit/43b6d08886e1a4f49da92a246223240281b7a8be))
* Use unique icon for Retry button in kill confirmation ([6629ec0](https://github.com/sase-org/sase-telegram/commit/6629ec08baf6c75279d914ec6297a0c7a6e3f672))
* Use unique icons for Resume and Wait telegram buttons ([4e765ae](https://github.com/sase-org/sase-telegram/commit/4e765aeffd61f9687f4fdae8ee8c3c33b0c38268))
* Wire /xprompts command into the Telegram bot ([2654ef3](https://github.com/sase-org/sase-telegram/commit/2654ef3b428892675f937da52cec86814a5c4971))


### Bug Fixes

* 'unknown' in /resume ([3e5eb01](https://github.com/sase-org/sase-telegram/commit/3e5eb01c44ceaae926d65be3802418a76b21351f))
* Add exclusive lock to prevent concurrent outbound runs from duplicating Telegram sends ([8d05aaf](https://github.com/sase-org/sase-telegram/commit/8d05aafe5dd0822c2bac27b8bdaf98dccc663be8))
* Advance high-water mark to last TUI activity time unconditionally ([1133933](https://github.com/sase-org/sase-telegram/commit/113393341c4b559e5971f3b634520e92282571bd))
* align changes command wording ([20095cf](https://github.com/sase-org/sase-telegram/commit/20095cf566a632012b9ebe9f82040e264121609c))
* allocate names for Telegram retry prompts ([7a9b50c](https://github.com/sase-org/sase-telegram/commit/7a9b50ca5568096aff15785dc3d51ca25c5aeea9))
* Always show Retry button on kill confirmations by falling back to raw_xprompt.md ([560d4d8](https://github.com/sase-org/sase-telegram/commit/560d4d82ccc4dc1e9ea14bf241eae38862858825))
* avoid Telegram auto-name launch race ([a5f47bd](https://github.com/sase-org/sase-telegram/commit/a5f47bdac7c2a9fdba3fc2ff009d49089b9c821c))
* confirm epic and legend Telegram plan actions ([a1a1590](https://github.com/sase-org/sase-telegram/commit/a1a15902f78c51d71e8b84cb9dd12651515f0186))
* duplicate notifications ([42c787d](https://github.com/sase-org/sase-telegram/commit/42c787d1682a73227c570fc38d5350f04b730467))
* Ensure kill confirmation message is always sent ([38dc5e9](https://github.com/sase-org/sase-telegram/commit/38dc5e90011fa1ac6566174de5760fd9403f72d7))
* Filter autonomous (approve) agents from .listx output ([1447ead](https://github.com/sase-org/sase-telegram/commit/1447eade1d2fc1d729c6855c859a81877943a6d2))
* Fix 7 test failures from stale assertions and missing attributes ([a82448d](https://github.com/sase-org/sase-telegram/commit/a82448d676946a83af060f9aa9f713f988a64f06))
* Fix expandable blockquote splitting at code block boundaries ([fc13405](https://github.com/sase-org/sase-telegram/commit/fc134056b866dccbb3f59efdcd649ae2edcd50dd))
* Fix Telegram blockquote splitting on blank lines ([ea8efe7](https://github.com/sase-org/sase-telegram/commit/ea8efe70b09c725d121a7012d926772da92de4bc))
* Handle 'Message is too long' by splitting and not retrying BadRequest ([9353f8b](https://github.com/sase-org/sase-telegram/commit/9353f8b3c98dc58c5be1754b9fd5db24276ef486))
* handle plural bead command in Telegram ([cf022f0](https://github.com/sase-org/sase-telegram/commit/cf022f0fcf723f126bca0a9528f35b5e149d2eb4))
* handle unset Telegram activity diagnostics paths ([2c34102](https://github.com/sase-org/sase-telegram/commit/2c34102c7d94fc15d26f1ac5e45fe461a04f7a2f))
* **inbound:** use launcher-returned agent name to build buttons ([265ca19](https://github.com/sase-org/sase-telegram/commit/265ca198a54e73f756ab7720c898d8184cf2874a))
* include in-progress beads in Telegram picker ([54885f6](https://github.com/sase-org/sase-telegram/commit/54885f6c03df9036ae1e88ee4a6f7dc2ae813080))
* list Telegram beads across known projects ([52d455f](https://github.com/sase-org/sase-telegram/commit/52d455f6e4cd16ce79e49a75d734f09d4600e331))
* Make PDF conversion robust with engine fallback chain ([172a8d1](https://github.com/sase-org/sase-telegram/commit/172a8d11af4634123aa23bc17acc126abf884971))
* Move Epic button to Feedback row in plan approval keyboard ([8bd8f10](https://github.com/sase-org/sase-telegram/commit/8bd8f10c1552e73b6b8e292005be2ec623cf5240))
* normalize Telegram VCS xprompt shorthand ([86fbef3](https://github.com/sase-org/sase-telegram/commit/86fbef375367256a6c57641d77d860f6d92f901c))
* Only advance high-water mark on successful Telegram sends ([5e156ee](https://github.com/sase-org/sase-telegram/commit/5e156ee2fff8e11d08330d404f233a7ce7745c94))
* preserve fenced commit messages in Telegram PDFs ([452d726](https://github.com/sase-org/sase-telegram/commit/452d72611ad27529539d90dfe64dd0529b902897))
* Prevent infinite resend loop for Telegram notifications ([8d3dcdf](https://github.com/sase-org/sase-telegram/commit/8d3dcdf7d0e451a5781ea232851442282c392ee3))
* Re-check idle state before each notification in outbound send loop ([9027b60](https://github.com/sase-org/sase-telegram/commit/9027b6028e62735e6803c6333ae334980082f08f))
* remember Telegram bead project context ([0115693](https://github.com/sase-org/sase-telegram/commit/0115693bd7e2af0d869e838d88b5940e34411339))
* Remove PID from agent launch Telegram notifications ([98565fe](https://github.com/sase-org/sase-telegram/commit/98565fe2d038588c561342d0df672fd2c17c3db3))
* rename plan run button to Approve ([f029783](https://github.com/sase-org/sase-telegram/commit/f0297835c878c51086454440630a696fc1597419))
* Rename reused loop variable to fix mypy type conflict ([65ee45c](https://github.com/sase-org/sase-telegram/commit/65ee45ce2076755e466a5f452bd343ff79cfb42a))
* rename Telegram kill retry action to redo ([afad609](https://github.com/sase-org/sase-telegram/commit/afad60947bf648bd9a115e85076a04e55b9db96c))
* Replace removed EASTERN_TZ constant with get_timezone() ([10fc31d](https://github.com/sase-org/sase-telegram/commit/10fc31d315e4130b04dd5e473a8b127020bcc289))
* Resolve paths before relative_to in plan copy button ([e0d72c9](https://github.com/sase-org/sase-telegram/commit/e0d72c9890ec05fbafd2ba4eb25cf3d0b8fdb297))
* Restore auto-name display in agent launch confirmation messages ([92240b2](https://github.com/sase-org/sase-telegram/commit/92240b28f57c1b7e4b95033ff8a3b20e64efed3c))
* Restore sase_chop_ prefix on entry point script names ([9da1227](https://github.com/sase-org/sase-telegram/commit/9da1227868db3d62e59c8ed3049f610aa11b0d5a))
* route Telegram multi-model launches through canonical pipeline ([1e1f227](https://github.com/sase-org/sase-telegram/commit/1e1f227ca3e7a27898bdd90d80f80ac954023531))
* sase axe errors due to rate limiting ([85de84c](https://github.com/sase-org/sase-telegram/commit/85de84c952e32b00c79a44f13faf693a9020a103))
* Save pending action immediately after send_message to fix race ([61bc78b](https://github.com/sase-org/sase-telegram/commit/61bc78bfb819f44a2c880f673afca9922f592a20))
* Save Telegram update offset before processing to prevent duplicate agent launches ([c60faf4](https://github.com/sase-org/sase-telegram/commit/c60faf4bb804cd186813f9c852938d1c8fb038b9))
* Skip auto-name prepend for `%r:N` Telegram prompts ([3103bb0](https://github.com/sase-org/sase-telegram/commit/3103bb0e81fe1850f3d3500325eb57baf8a5cda3))
* Skip pre-TUI-quit notifications in Telegram outbound ([bb825a8](https://github.com/sase-org/sase-telegram/commit/bb825a88e807acb341f14d2bc79f6466fa74f96d))
* Skip Retry button when prompt exceeds CopyTextButton 256-char limit ([a825247](https://github.com/sase-org/sase-telegram/commit/a825247a2c35aa696931840b559d70f01a8ed98b))
* Start attaching files ([4d202ba](https://github.com/sase-org/sase-telegram/commit/4d202ba47dc5f39049102303f92ca3da3ecc055d))
* Stop advancing HWM based on TUI activity time ([5bfa60b](https://github.com/sase-org/sase-telegram/commit/5bfa60b2e58185eb6e4b18019c935cb115cd12fc))
* Stop filtering dismissed notifications in Telegram outbound ([ca8782b](https://github.com/sase-org/sase-telegram/commit/ca8782b5c3d4724ca2c7fdf7a562d2a4e0617859))
* Update imports after list_running_agents/kill_named_agent moved to sase.agent.running ([8a61d2f](https://github.com/sase-org/sase-telegram/commit/8a61d2f0ae4150ab57044ac8033142f1a7f9a575))
* Use wait directive in launch message buttons and add Resume button ([efc8eab](https://github.com/sase-org/sase-telegram/commit/efc8eab487b2d8271d0cde09e80fc8a64c01722b))
