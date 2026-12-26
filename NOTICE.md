# Notice & Compliance Boundaries

**`z502-patch`** — Clean-room modular firmware patch framework and native on-camera menu toolkit for **Nikon Z50II (Firmware C1.03)**.

## License

This repository is licensed under the **GNU Affero General Public License v3.0 or later** (`AGPL-3.0-or-later`; full text in [LICENSE](LICENSE)).

All redistributions and derivative works must preserve copyright notices, license text, and full clean-room source disclosure (`firmware/`, `z502patch/`, `runtime/`, `features/`, `tests/`, and `tools/`).

## Strict Legal, Anti-Circumvention & IP Boundaries

To ensure strict legal and regulatory compliance across jurisdictions:

1. **NO Nikon Firmware Distributed**: This repository contains **zero** Nikon firmware images (`.bin`, `.bi`, `.fw`), ROM dumps, or unmodified vendor code/assets.
2. **NO Cryptographic Keys or Decryption Tools**: This repository does **NOT** contain, request, or link to any cryptographic keys, signing certificates, firmware decryption/extraction tools, exploit chains, or DRM/anti-circumvention bypass utilities. Users must legally own their camera hardware and independently supply their own stock C1.03 EG image (`eg2295_0103d0.bi`) locally via `$Z502_STOCK_EG` when building from source.
3. **Zero Proprietary Binary Assets or Model Weights**: No third-party binary arenas, neural network weights, or copyrighted sound samples are included. Custom shutter sounds are strictly user-supplied `.wav` files placed on the user's own SD card (zero built-in audio samples are bundled).
4. **Pure Differential `.zplugin` Releases**: Any prebuilt `.zplugin` release packages under `releases/` use the SAPLUGIN v6 differential format containing **0 bytes of unmodified stock Nikon firmware** — only our clean-room compiled AArch64 payload and minimal checked interface patch records.
5. **Minimal Functional Compatibility Anchors**: Numeric addresses and 4-byte pre-image guard words in `firmware/z50ii_c103/` are strictly functional interoperability offsets used as fail-closed safety guards to verify target firmware identity before patching.
6. **No Affiliation**: This is an independent, unofficial open-source research project. It is **not** affiliated with, endorsed by, or supported by Nikon Corporation or Adobe Inc. All trademarks belong to their respective owners.
7. **User Responsibility**: Users are solely responsible for ensuring that downloading, compiling, flashing, and operating any firmware modification complies with applicable local laws, warranty terms, and regulations.

## Acknowledgements & Upstream References

Sincere thanks to the open-source researchers, authors, and community projects whose engineering and documentation made `z502-patch` possible:

- **[Wayne-u/z52-patch](https://github.com/Wayne-u/z52-patch)**: Primary architectural inspiration for the 4-layer target-agnostic build pipeline, pure-RO freestanding runtime, multi-domain native Nikon menu engine (`menu_kit` / `menu_catalog` / `menu_gen`), `0x0F0B` CRC-8 persistence layout, and Firmware Version status line design.
- **[Z50IItset/z502-precapture-c103](https://github.com/Z50IItset/z502-precapture-c103)** (`AGPL-3.0-or-later`): Upstream source for the hardware-verified Z50II C1.03 A2 table-free C15/C30 14-bit TicoRAW pre-capture pipeline (`V1.1`) and all-profile smooth battery HUD (`v18`).
- **[AnyZcam/ZFlashKit](https://github.com/AnyZcam/ZFlashKit)** (`anyz.cam`): External SAPLUGIN v6 format specification and end-user flashing / revert utility (`ZFlashKit` / SAPP). Used strictly externally; no `ZFlashCore` source code is bundled here.
- **[RdWing/z63patch](https://github.com/RdWing/z63patch)** (`AGPL-3.0`): Conceptual foundation for the table-free A2 RAW pre-capture lifecycle (`mark` / `keep` / `restore` / `fill`).
- **[PIPA12344/z8-card-wav](https://github.com/PIPA12344/z8-card-wav)** (`GPL-3.0`): Design reference for bounded directory enumeration, strict RIFF/WAVE validation, DMA cache coherence, and 192-byte Audio Manager timing alignment.
- **[QHXWL/zf-burst-precapture](https://github.com/QHXWL/zf-burst-precapture)**: Conceptual/format reference for TicoRAW HE CBR length calculation, preview `SubIFD` structure, and Adobe Camera Raw `0xC7D5` compatibility tags.
- **[Make-Z63-Great-Again/Z63-Ultra](https://github.com/Make-Z63-Great-Again/Z63-Ultra)** & **[Ran-ying](https://github.com/Ran-ying)** & **[XinmiaoZhao/NikonFirmwarePatch](https://github.com/XinmiaoZhao/NikonFirmwarePatch)**: Broader Nikon EXPEED 7 research, documentation, and ecosystem insights.
- **[YCX81/z8-extended](https://github.com/YCX81/z8-extended)** & **[YCX81/expeed7-models](https://github.com/YCX81/expeed7-models)**: Architectural research reference for EXPEED 7 `CvAlgorithmService` / `SubjectSelectService` / `SubjectDb` multi-face selection pipelines, clean-room Nikon Zf silver-halide film grain tone-curve & twisted-torus tiling mathematics, and user-supplied external model formats (`z502-patch` implements its Z50II runtime clean-room under `AGPL-3.0-or-later` and bundles zero third-party model weights or proprietary assets).

## Warranty & Risk Disclaimer

THE SOFTWARE AND DOCUMENTATION ARE PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED. Writing to SPI NOR flash and running custom EL1 code carries inherent risk of camera malfunction, card corruption, data loss, or voiding manufacturer warranty. Always verify your firmware version (`C1.03`), always **Revert** before flashing a new plugin, and keep a known-good recovery method ready before proceeding.
