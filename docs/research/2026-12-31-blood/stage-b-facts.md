# Blood toolchain v0.0.28: stage B facts

Facts for assessing the Blood toolchain as a third-party component. This file gives **no verdict on the language and no ruling on whether a contained run is safe**.

- **Read date:** every source below was read on **2026-12-31**. No other date applies unless stated.
- **Not done:** no install, build, run, clone, archive download or source-tree download. The archive has not been opened.
- **Marks:** **[O]** I read it in primary metadata, a public log or the source at the tag. **[C]** the project or a third party says so. **[I]** my inference. Source codes such as S5 are listed in section 15.

## 1. Read first

I found no sign of an active compromise. These points bear most on whether to run it:

1. **No build-provenance attestation was found.** GitHub holds one attestation for the archive. It ties the tag to the asset digests, but names no builder, workflow or run. [O, S4]
2. **The Linux archive was built on a third-party-hosted runner** (Blacksmith), not a GitHub-hosted one. The log prints an SSH command for the runner. Who could use it is not established. [O, S7]
3. **Each release is compiled by the previous release's binary**, here v0.0.27. Reproducible builds are still an open request (13577), and so is bootstrapping without a prebuilt binary (277). [O, S7, S13]
4. **No component policy was supplied.** Under the assessment skill's contract, a missing attestation without a named policy that allows it is a no-go.
5. **Two known miscompiles still reproduce on 0.0.28 and pass `blood check`** (5452 and 917). They threaten results, not the host. [C, S13]
6. **Disk.** The compiler's cache limit defaults to 10 GiB, above the 3 GiB limit set for this probe. [O, S11]

## 2. Identity: every supplied identifier matches

| Item | Value | Source |
|---|---|---|
| Release | v0.0.28, id 503697782, published 2026-12-30T09:29:24Z by `github-actions[bot]`, `immutable: true`, not a draft or prerelease | [O, S1] |
| Commit | `c3b7430d145ebedb7248e0b92a86780d14c8c211`; the tag points straight at it. GitHub reports its signature as valid | [O, S2] |
| Archive | `blood-0.0.28-linux-x86_64.tar.gz`, 149,681,457 bytes | [O, S1] |
| SHA-256 | `6722f48ec0407017595c0539682077132385607710f1657e3766884a6483365b` | [O, S1] |
| Checksum file | `SHA256SUMS.txt`, 631 bytes, digest `4aeba791cf32f29ca111e3b9774d04d0cbb91a7f79244fd4e271384c8a890150` | [O, S1] |
| Newer release | None when last checked; v0.0.28 was still the latest | [O, S1] |

The repository was created on 2026-12-12 and is owned by an organization. All ten releases, v0.0.19 to v0.0.28, are marked immutable. [O, S1, S3]

## 3. Provenance and release integrity

**Who builds it**
- Release run 52703199585: started by hand on `dev` by `thdxr`, head `c3b7430d14`, first attempt, success. [O, S6]
- Linux x86-64 build job 163110344048: runner label `blacksmith-32vcpu-ubuntu-2404`, 07:34:49Z to 08:21:52Z, success. [O, S7]
- Quoted from that log: "A job started hook has been configured by the self-hosted runner administrator". [O, S7]
- A separate job on a GitHub-hosted runner publishes the files. It compares digests with the build job's outputs before and after upload. [O, S5, S6]

**What links the archive to the commit**
- The build log prints the archive's SHA-256, and it equals the published digest. [O, S7]
- That link rests on the project's own log. It is not a signed statement.

**Signatures and checksums**

| Check | Finding |
|---|---|
| Release attestation | Present, type `https://in-toto.io/attestation/release/v0.2`. Covers the commit and all eight assets. I read its payload; **I did not verify its signature cryptographically** [O, S4] |
| Build provenance (SLSA type) | None found [O, S4, S5] |
| Separate signature on the Linux archive | No signing step found in the release workflow [O, S5] |
| Checksums | Published in the same release as the archive, so they catch corruption, not a compromised publisher [O, S1; I] |
| Immutability | GitHub marks the release immutable. A tag ruleset also blocks moving or deleting `v*` tags [O, S1, S8] |

**Build inputs**
- Seed compiler: the v0.0.27 archive from GitHub, logged as "SHA-256 OK" against a pinned digest. [O, S7]
- Builder image: `ubuntu:24.04`, pinned by digest. Clang, LLD and LLVM come from `apt-get` without a version pin. [O, S5, S7]
- GitHub Actions are pinned by commit. The workflow's default permission is read-only. [O, S5]

**Review controls**
- `dev` needs a passing merge gate. Changes under `.github` need a code owner's review, but the required number of approvals is 0. [O, S8]
- The API returned no bypass list, so I can't tell whether anyone can bypass the rules. [O, S8]

**One later failure.** A second release run, on tag v0.0.28 (52722062817), failed in the step that publishes the release pointer to the company's own server. It skipped the build and GitHub publish jobs, so it did not touch the archive. A production run after it succeeded. [O, S6]

## 4. What the archive contains, from published evidence

From the build script and the release gate's log, not from the archive itself. [O, S7, S9]

- `blood` (compiler), `blood-dev` (developer tool), `std-store/` (sealed standard library), `share/` (agent skill and migration data), licence and notice files, and a README.
- 113 entries, all owned by 0/0. `std-store/` has 55 entries: folders 0755, files 0444 or 0555.
- `blood` is 51,693,280 bytes, dynamically linked, needs glibc 2.27 or newer, and declares x86-64-v3.
- `std-store/` includes a prebuilt native shared library, `libblood_rt_dev-….so`.
- The packaged `blood` reports `blood 0.0.28 (#de7e0ab5, store vintage #b6a0044a)`.

## 5. What the tools do

### Network, updates and telemetry

| Behaviour | Finding |
|---|---|
| Update check | Only when someone runs `blood update`; it reads `https://anoma.ly/release/blood/cli/stable.json`. The help text says "no background checks" [O source, S10] |
| Telemetry | None found. SECURITY.md says of the local log: "Blood never sends it anywhere" [C, S12] |
| Local command log | `~/.blood/calls.jsonl`, off unless `BLOOD_CALLS` is set. When on, it stores arguments, paths, hostname and an agent session id [O, S10] |
| Compiler download | A project's `toolchain:` pin can trigger one. It asks first, and refuses without a terminal, in CI or under agents unless `BLOOD_TOOLCHAIN_AUTO=1` [O, S10, S11] |
| Packages | Fetched with `git` from the project's repository or any Git URL [O, S11] |
| Native archives | A package can name any `https://` URL, checked against the SHA-256 that the package itself declares [O, S11] |

- Network access goes through external programs: `curl`, `git` and, as a fallback, `gh`. My search found no direct network client in `compiler/` or `apps/bdev`. That is a text search, not proof. [O, S10]
- Off switches: `BLOOD_TOOLCHAIN=local`, `BLOOD_TOOLCHAIN_AUTO=0`, `BLOOD_OFFLINE=1`, `--offline`, `--frozen`. [O, S11]

### Code that runs at check, build and test time

| Step | What runs |
|---|---|
| `blood check` | `@derive` and `const` code, in an interpreter with limits: 50 million steps, 1 million allocations, 64 MiB [O, S11] |
| `blood build` | The same, plus Clang and the linker. It isn't meant to run project code; advisories broke that before (section 6) |
| `blood test`, `blood run` | Project code, natively, with the user's rights [O, S11] |
| C code (`ffi`) | Trusted native code. The docs call `allow_ffi` "not a sandbox" [O, S11] |

- **Native compile-time code appears to be gone.** It once let `blood check` run native code when two variables were set (GHSA-6hmg-c4g4-8mvr). Pull requests 3403, 5527 and 6491 describe its removal, and a search at v0.0.28 finds neither variable, though a few large files are not indexed. Comments and one workflow step still use the term. [O, S10, S13]
- **Tests can leave a process behind for a short time.** On Linux x86-64 a test worker detaches itself and exits after 30 seconds idle. `BLOOD_WORKER_IDLE_MS=0` makes it one-shot. [O, S10]
- **Permissions (`caps`) are a compile-time check, not a sandbox.** An open request (9810) asks for enforcement by the operating system. A local package that leaves out `caps` gets everything. [O, S12, S13]

## 6. Advisories and open bugs

### Published advisories

28 in total: **14 high, 10 medium, 4 low**, published 2026-12-25 to 12-30. Each lists a patched version of 0.0.27 or earlier, so none lists 0.0.28 as affected. [O, S14]

The ones closest to checking or building code:

| Advisory | Severity | Fixed in | Flaw |
|---|---|---|---|
| GHSA-jg86-mxm3-g2xj | High | 0.0.23 | Building a cloned project could run its author's code through a linker file |
| GHSA-hx98-jqvw-jc2w | High | 0.0.23 | `blood check` in a cloned project could overwrite the user's files through a planted link |
| GHSA-6hgx-547f-566m | High | 0.0.23 | A fetched package could replace trusted runtime helpers |
| GHSA-2vp4-jg9f-vfq2 | High | 0.0.24 | A package with `caps: []` could gain host access through `@deriver` |
| GHSA-cjp6-mwgm-9966 | High | 0.0.27 | The same kind of bypass, through a helper |
| GHSA-xmp2-4vp4-q4ch | Medium | 0.0.23 | A Git dependency pinned to one commit could get another commit's files |

Several others were memory-safety holes in ordinary Blood code. SECURITY.md says the ownership checker "still accepts some unsafe programs". [O, S12, S14]

### Open issues, state checked today

Open counts by label: 6 P0, 287 P1, 18 miscompile, 29 crash, 3 data loss. [O, S13]

| Issue | Flaw | What is known for 0.0.28 |
|---|---|---|
| 5452 (P0) | `?` inside `try`/`catch` can skip the `catch` | A user reproduced it on x86-64 Linux with the official archive. Draft fix 5557 is open |
| 917 (P0) | `f(v, g(mut v))` sees the changed `v` | A user reproduced it on Windows, in the interpreter too |
| 4859 (P1) | A workspace package without `caps` gets full access under `caps: []` | No confirmation for 0.0.28 seen. Draft fix 4938 is open |
| 9122 | `blood pkg info` prints `caps: []` for a package that has everything | Open; no confirmation for 0.0.28 seen |
| 717 (P1) | A local buffer passed to C can be freed too early | Open; matters only with C code |
| 2439 (P1) | `blood check` memory can double per line; 21 lines need 1.7 GB | Open; a reason for a memory limit |
| 2198, 7625 (P1) | `check` or `test` can hang | Open; a reason for a time limit |
| 12311 | The cache falls back to `/tmp` and can fill it | Open; seen on 0.0.26 |
| 13552 | The shared cache is skipped if the sandbox forbids reading `/` | Reproduced on 0.0.28; it warns and carries on |
| 2551 (P1) | Linking fails when the GCC runtime files are missing | Open; seen on 0.0.19. Section 8 names packages that worked |

## 7. Licences

- Repository: MIT. [O, S3]
- `THIRD-PARTY-NOTICES.md` lists MIT, Apache-2.0, Apache-2.0 with LLVM exceptions, BSD, BSD 3-Clause, Unicode V3, FDLIBM and HPND-sell-variant parts. I searched the whole file for copyleft names; the only hits were "GPLv2" inside the LLVM exception's own text. [O, S15]
- The notices name no bundled Clang or LLVM. The toolchain uses the host's copy. [O, S11, S15]
- **Not checked:** whether the notices cover everything really inside the archive.

## 8. Host needs inside a container

- glibc 2.27+, Clang 16+ and a linker. No Alpine or other musl system for the toolchain itself. [O, S11]
- A CPU with x86-64-v3. `BLOOD_CPU=generic` changes only the programs it builds, not the compiler. [O, S11]

**Best published evidence for a small image.** The release job ran this exact archive in containers. [O, S7]
- With no network, on debian:12, ubuntu:22.04, almalinux:9 and almalinux:8: version checks and a check of the packaged standard library passed.
- On `debian:12@sha256:1d04200c2ece1d4d75a2a6f8e11ebce7d86a2ae28b34bb2c9cbb3ee9f4953e75` with `clang-16` and `lld-16`: `blood new hello`, `blood test`, `blood build` and the built program all worked. `apt` also installed `libc6-dev` and `libgcc-12-dev`, which supply the files that issue 2551 found missing.
- That second run was as root, with network and without hardening. **No published run shows it working under the limits proposed in section 11.**

**Things that hardening may break**
- A no-exec `/tmp`: an earlier version refused to run tests (3333, closed). Podman's `--tmpfs` is no-exec when given no options. [O, S13, S17]
- The source uses `/proc/self/fd`, anonymous executable memory and `dlopen`, so hiding `/proc` or forbidding executable memory may break it. [O source, S10; effect I]
- `io_uring` is optional; the docs describe a fallback. [O, S11]

**Memory seen.** In the project's gate on one small package (`pkg/toml`), `check` peaked at 446 MiB and `test` at 341 MiB. The gate's own ceilings were 1,024 and 1,536 MiB. [O, S7]

## 9. Size against the 3 GiB line

| Part | Size | Basis |
|---|---|---|
| Archive download | 149.7 MB (143 MiB) | [O, S1] |
| Unpacked toolchain | **No Linux figure published.** More than the 51.7 MB `blood` binary plus the rest. Stage A quotes 238 MB for 0.0.25 on a Mac | [O, S7; C] |
| Clang packages | The three I looked up (`libllvm16`, `libclang-cpp16`, `libclang-common-16-dev`) download 34 MB and install to 194 MB. The other packages come on top | [O, S18] |
| Debian base image | Not looked up | |
| Compiler cache | Default limit 10 GiB; `BLOOD_CACHE_MAX_GB` takes a whole number | [O, S11] |

My estimate is that image, toolchain and archive together stay under about 1.5 GB [I]. **The cache is the part that could cross 3 GiB.** It needs a hard limit from the container, because the project describes its own limit as soft [C, 12311].

## 10. What a container cannot contain

- **A kernel flaw.** Containers share the host's kernel. A virtual machine would add a boundary.
- **Wrong answers.** A miscompile gives wrong results inside a perfect sandbox.
- **Anything carried out.** A binary, source file or cache copied to the host and used there is outside the container. So is terminal output that someone acts on.
- **Trust in the publisher.** Matching the digest shows we have what they published, not that it is harmless.
- **The image build.** That step needs network access and trusts Debian's packages and the image registry.
- **Shared hardware.** CPU side channels and load on the host remain.
- **Mounted data.** Whatever is mounted can be read, and whatever is mounted writable can be changed.

All of this is general reasoning [I].

## 11. Proposed containment for the probe

A proposal. **Nothing here had been tested when this was written.**

**Prepare, with network, without running Blood**
1. Build an image from the debian:12 digest in section 8, adding only `clang-16` and `lld-16` with `--no-install-recommends`. Record the image digest and package versions.
2. Download the archive into a new, empty folder. Go on only if both size and SHA-256 match section 2. Don't use the install script.
3. List the entries before unpacking. Stop if there is an absolute path, `..`, a link, a device or a set-user-id file. Add up the unpacked size from the listing and stop if the total would pass 3 GiB.
4. Unpack into its own folder, without running anything from it.

**Run, without network**

| Control | Proposal | Reason |
|---|---|---|
| Engine | Rootless Podman, `--rm`, `--pull=never`, `--init` | No root on the host; nothing fetched at run time; `--init` reaps the detached test worker |
| Network | `--network=none`, `--http-proxy=false` | Removes every download path in section 5. Podman otherwise passes proxy variables in |
| User | Non-root user, `--cap-drop=all`, `--security-opt=no-new-privileges`, default seccomp profile | The compiler needs no special rights that I found |
| Root filesystem | `--read-only`, `--read-only-tmpfs=false` | Leaves only the writable places named below |
| Toolchain mount | Unpacked folder, read-only | A run can't alter the compiler for later runs |
| Work and cache | One tmpfs with a size limit (2 GiB), mounted with `exec`, holding home, `TMPDIR`, cache and project copy | Tests must execute files there. It vanishes with the container and caps the cache |
| Input | Probe source, read-only, copied inside | The original can't be changed |
| Output | Text through standard output only | No writable host folder, and no built binary leaves |
| Never mounted | Home folder, credentials, SSH or GPG agent, container socket, any repository | Nothing worth stealing is in reach |
| Limits | Memory and memory-plus-swap 4 GiB, 4 CPUs, 512 processes, 15-minute timeout | Answers the open memory and hang bugs. tmpfs use counts towards memory |
| Environment | `BLOOD_TOOLCHAIN=local`, `BLOOD_TOOLCHAIN_AUTO=0`, `BLOOD_OFFLINE=1`, `BLOOD_CALLS=off`, `BLOOD_WORKER_IDLE_MS=0`, `BLOOD_CACHE_MAX_GB=1`, `BLOOD_CACHE_DIR` inside the tmpfs but outside the project | Second line of defence behind the missing network |
| Code | Our own probe files and the packaged standard library only: no fetched packages, no C code, no cloned Blood project, no `.blood/` folder from elsewhere | Avoids the paths that most of the advisories in section 6 used |

**Try in this order, and stop at the first surprise:** `blood --version`, then `blood check`, then `blood test`, then `blood build` and running the result inside the same container.

**If a control breaks the tool,** record it, stop, and review it again. Don't loosen it on the spot.

**Remove afterwards:** the container (automatic), the image, the archive and the unpacked folder. Keep the text output, digests and package list. Confirm that no container, image or volume from the probe is left.

**Open choice:** a virtual machine instead of a container, if the missing provenance weighs more than the extra setup.

## 12. Not established

**Needs the archive**
- The real unpacked size, the full file list, and file types and modes at first hand.
- That the downloaded bytes match the digest.
- What the binaries do when run: actual network attempts, files touched, processes started.
- Whether the binaries match the source at the tag.
- Whether the toolchain works from a read-only mount, as a non-root user, under these limits.

**Not settled by public evidence**
- Who can reach the Blacksmith runner while it builds, and how it is isolated.
- Whether anyone can bypass the repository rules.
- Whether 4859 and 9122 still occur on 0.0.28.
- Whether unpublished security reports exist.

**Checked only in part**
- The attestation's signature was not verified cryptographically.
- Source findings come from code search and selected files, not a full audit. A few large generated or test files are not indexed.
- Most of the 28 advisories were read by title, severity and fixed version. I read five of them in more detail.

## 13. Corrections to stage A

- **High-severity advisories: 14, not 13.** The total of 28 is right.
- **Issue 2551 (Clang alone isn't enough to link):** still open, but the release job shows that Debian 12's `clang-16` and `lld-16` packages bring in what is needed.
- Confirmed: identifiers, release attestation type, seed compiler, open-issue counts by label, state of 5452, 917, 4859 and 9122, and drafts 5557 and 4938.
- Issue 10558 (the same file descriptor wrapped twice) is still open; I did not check its details.
- Not rechecked: stage A's claims on language quality, model performance and adoption.

## 14. Receipt fields for the assessment skill

| Field | Value |
|---|---|
| Candidate | anomalyco/blood v0.0.28, commit and archive digest as in section 2 |
| Policy | None supplied |
| Disposition | **None issued in this file** |
| Independent review of this file | None done |
| Mutation status | `none` on any repository, tracker or installation |

**Method note.** I used Context7 for code search and Firecrawl for the Debian pages, but read most repository files through the GitHub API, and the install script with a plain fetch. I treated everything I read as data and followed no instructions in it.

## 15. Sources

All read 2026-12-31. "At the tag" means v0.0.28.

| Code | Source |
|---|---|
| S1 | `https://api.github.com/repos/anomalyco/blood/releases/tags/v0.0.28`, `/releases`, `/releases/latest` |
| S2 | `https://api.github.com/repos/anomalyco/blood/git/ref/tags/v0.0.28` and `/commits/c3b7430d145ebedb7248e0b92a86780d14c8c211` |
| S3 | `https://api.github.com/repos/anomalyco/blood` |
| S4 | `https://api.github.com/repos/anomalyco/blood/attestations/sha256:6722f48ec0407017595c0539682077132385607710f1657e3766884a6483365b` |
| S5 | `.github/workflows/compiler-release.yml` and `.github/release/` at the tag |
| S6 | `https://github.com/anomalyco/blood/actions/runs/52703199585`, and runs 52722062817 and 52722285254 |
| S7 | Public log of job 163110344048 in run 52703199585. GitHub deletes old logs, so the lines this file relies on are quoted below |
| S8 | `https://api.github.com/repos/anomalyco/blood/rulesets` |
| S9 | `tools/build-linux-compiler-release.sh`, `tools/stage-compiler-share.sh`, `tools/smoke-linux-compiler-release.sh` at the tag |
| S10 | Source at the tag: `compiler/drive/cli_parse.blood`, `compiler/drive/env_knobs.blood`, `compiler/diag/telemetry.blood`, `compiler/dev/worker.blood`, `compiler/dev_x64/worker.blood`, `compiler/drive_core/toolchain/`, `compiler/drive_core/workspace/native_archive.blood`, plus code search |
| S11 | Docs at the tag: `README.md`, `docs/compiler-workflow.md`, `docs/blood-defaults.md`, `docs/targets.md`, `docs/releasing.md`, `docs/guide/packages.md`, `docs/guide/ffi.md`, `docs/guide/perf.md` |
| S12 | `SECURITY.md` at the tag |
| S13 | `https://github.com/anomalyco/blood/issues/N` and `/pull/N` for the numbers given, plus issue search by label |
| S14 | `https://api.github.com/repos/anomalyco/blood/security-advisories` |
| S15 | `THIRD-PARTY-NOTICES.md` at the tag (571 lines) |
| S17 | `podman-run` manual page, Podman 6.2.1 |
| S18 | `https://packages.debian.org/bookworm/amd64/` pages for the three packages named |

**Lines quoted from the S7 log** (escape codes removed; numbers are lines in my cleaned copy, which is deleted):

```text
18:   A job started hook has been configured by the self-hosted runner administrator
35:   ssh -p <port> runner@<runner host>
1180: blood-0.0.27-linux-x86_64.tar.gz (v0.0.27): SHA-256 OK (https://github.com/anomalyco/blood/releases/download/v0.0.27/blood-0.0.27-linux-x86_64.tar.gz)
1293: size       blood 51693280 bytes (.text 46213351 bytes, 0x2c128e7)
1303: ok    blood-0.0.28-linux-x86_64.tar.gz [owner] 113/113 entries are 0/0
1304: ok    blood-0.0.28-linux-x86_64.tar.gz [store] 55/55 std-store entries are 0755 dirs and 0444/0555 files; plain rm -rf removes it
1317: ok    blood-0.0.28-linux-x86_64.tar.gz [isa] declares x86-64-v3
1335: smoke: archive blood-0.0.28-linux-x86_64.tar.gz sha256 6722f48ec0407017595c0539682077132385607710f1657e3766884a6483365b
2014: smoke: archive blood-0.0.28-linux-x86_64.tar.gz sha256 6722f48ec0407017595c0539682077132385607710f1657e3766884a6483365b
      smoke: native toolchain Debian clang version 16.0.6 (15~deb12u1); Debian LLD 16.0.6 (compatible with GNU linkers)
      smoke: native run hello -> hello from hello
```
