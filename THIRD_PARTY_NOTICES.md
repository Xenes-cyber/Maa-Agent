# Third-party dependencies and sources

Maa-Agent project code is licensed under AGPL-3.0-only; see LICENSE.
The user-provided logo is project branding featuring game-related artwork;
the code license does not grant rights to third-party characters or artwork.

This repository exports project source only. It does not redistribute these
projects' binaries, OCR models, templates, documentation mirrors or game assets.
Users install upstream tools/resources separately; their licenses still apply.

- MAA Core: https://github.com/MaaAssistantArknights/MaaAssistantArknights
  License and additional README notices must be consulted (AGPLv3 license text).
- maa-cli: https://github.com/MaaAssistantArknights/maa-cli (AGPLv3 license text).
- MaaFramework 5.14.3: https://github.com/MaaXYZ/MaaFramework/tree/v5.14.3
  LGPLv3; installed as the maafw Python dependency.
- Pillow: https://github.com/python-pillow/Pillow (see upstream LICENSE).
- NumPy: https://github.com/numpy/numpy (see upstream LICENSE).
- Optional MCP Python SDK: https://github.com/modelcontextprotocol/python-sdk
  (see upstream LICENSE).
- Operator metadata: https://prts.wiki/ ; fetched on demand, with source recorded.
- Community battle scripts: https://prts.plus/ ; author terms must be checked
  individually. None are included in this repository.

Runtime observation copies selected models/templates from the user's installed
MAA resources into local cache. Do not publish that cache as project-owned assets.
This provenance list does not relicense any upstream material.

Windows upstream-compatibility CI downloads official MaaCore/maa-cli release
archives into its temporary runner storage. Their original license, README and
additional user notices remain applicable. These archives are verification
inputs, separate from this repository's source distribution.

## Design references for the agent feedback loop

The following repositories informed the independently integrated CLI features:

- mansicer/MaaPilot: https://github.com/mansicer/MaaPilot (AGPL-3.0).
  Failure evidence, log facts, strategy stripping, system-entity classification,
  progressive skills and generated harness policy ideas.
- github19155/arknights-auto-try: https://github.com/github19155/arknights-auto-try
  (AGPL-3.0). Map/range intelligence and battle-frame review ideas.
- OriginiumLab/MAA-PRTS: https://github.com/OriginiumLab/MAA-PRTS (MIT;
  Copyright (c) 2026 MAA-PRTS contributors). Combined keyword/stage queries,
  account-fit categories and stopped-native-session navigation ideas.

Game tables are fetched on explicit request from
https://github.com/Kengxxiao/ArknightsGameData into ignored local data storage.
Game data and artwork remain with their respective rights holders. The project
source distribution includes neither downloaded tables nor gameplay recordings.
The upstream repositories' license files remain authoritative for their material.
