# Stage A report: the Blood programming language

Reading only. Nothing from the project was downloaded, installed, built or run, and nothing was posted. This report gives no verdict.

Every source was read on **2026-12-31**. Unless a line says otherwise, statements about the code and docs are for tag **v0.0.28**, commit `c3b7430d145ebedb7248e0b92a86780d14c8c211`.

**How to read the citations.** `[S5 P]` means source S5, kind "primary". The source list with URLs is at the end.

| Mark | Kind |
|---|---|
| P | primary |
| I | independent with method |
| O | independent opinion |
| M | maker's claim |
| X | seen only as a search excerpt, not read in full; never used to judge a condition |
| N | my own inference or general knowledge, no source; never used to judge a condition |

"Observed in the probe" does not occur in this stage.

## 1. Short answers

- **Project:** `anomalyco/blood`, by Anomaly, the makers of OpenCode. One candidate remains, so the stop condition for question 1 did not trigger.
- **What it is:** a compiled general-purpose language, ten days public, that calls itself "early pre-alpha". It checks ownership without a garbage collector, and each function's signature lists the outside services it uses.
- **Can agents write it?** Yes, with strong models, at a price. In the largest independent test, Opus 5.6 and Astra passed every hidden test. Blood cost those two 1.7 and 1.8 times the average of Go, Rust and TypeScript. In a first round of much smaller programs, built by three cheaper models, it cost 2.8 times as much [S20 I].
- **Most promising property:** an undeclared outside effect (file, network, process, clock, environment) is refused at compile time.
- **Strongest evidence against:** two open wrong-result bugs that `blood check` accepts are confirmed on v0.0.28. One makes an error skip its `catch`, and it was reproduced on x86-64 Linux with the official release archive.
- **What no source shows:** that the effect check leads to fewer defects in agent-written code, or that it beats what we could get from a lint rule plus a sandbox.

## 2. The eight conditions: what stage A can and cannot settle

Only P and I evidence is used here.

| # | Condition | What stage A settles | What it cannot settle |
|---|---|---|---|
| 1 | Identity | **Settled.** The site's own metadata names the repository, and the repository names the site [S1 P, S2 P]. A second project says in its own README that it is unrelated [S3 P]. | Nothing. |
| 2 | Licence | **Settled for the text.** MIT, for the whole repository including the compiler and std [S4 P]. I found no term that restricts programs written in Blood. | One detail to note: MIT asks that its notice go with "substantial portions" of the software, and I found no runtime exception. That could matter only if we distribute binaries (N). I read lines 1–120 of the third-party notices, not the rest. |
| 3 | Obtainable safely | **Settled on paper.** Pinned archive, published SHA-256, immutable release, no account, and a manual download-verify-unpack recipe [S5 P, S6 P, S7 P]. | That the fetched file really matches, and that the toolchain makes no surprise network call. Stage B. |
| 4 | Runs here | Requirements are known, and Linux x86-64 is tested in the project's CI on Ubuntu 24.04 [S8 P, S9 P]. | All of it: toolchain, first example and test sample in our container. Stage B. |
| 5 | Agents can write it | Strong models can write working Blood [S20 I, S21 I]. | Whether one does it within **five build-and-fix rounds**. Existing numbers make this a real risk; see 5.2. Stage C. |
| 6 | A real benefit | Independent tests show undeclared effects being refused [S22 I, S23 I]. | (a) That this reduces defects in agent-written code: no source shows it. (b) That it isn't available at similar cost from what we use. Deno and Ruff cover part of it [S30 P, S31 P]. Stages B and C. |
| 7 | A trial that fits | Candidates exist (question 17). | The actual budget and removability of one trial. Cost is the open risk: independent averages run from 1.3 to 2.8 times, and one model paid 3.6 times on one program [S20 I, S21 I]. The map accepts up to 2 and fails above 3. |
| 8 | No blocker | Activity is met by a wide margin: release on 2026-12-30, and `dev` is 642 commits ahead of it [S1 P]. All 28 published advisories list a fix in 0.0.27 or earlier [S10 P]. **Known unfixed flaws exist**, listed in question 11. | Whether one of them "touches the trial's use" depends on the program chosen. Judge this again on the day, because the list changes daily. |

## 3. The 17 questions

### Q1. Which project?

- **`anomalyco/blood`** (https://github.com/anomalyco/blood, https://blood-lang.org). Created 2026-12-12; first public release v0.0.19 on 2026-12-22; 29,958 stars and 1,479 forks when read [S1 P].
- **`jkindrix/blood`**: a different language. Created 2026-01-09, 207 stars, "one-person research project", no version tag. Its README says other languages named Blood are unrelated [S3 P].
- Not candidates: a Rust rewrite (`swombat/haemoglobin`), a fork (`JackShort/venom`) and many link lists [S1 P, by GitHub search].
- The timing, the public attention and the agent angle all point to the first one (N).
- **Gap:** I did not search for older or joke languages of this name beyond GitHub, Context7 and two web searches.

### Q2. What is it for, who made it, and was it designed for agents?

- General-purpose; compiles to native code and WebAssembly through LLVM/Clang; the compiler is written in Blood [S2 P, S8 P].
- Made by Anomaly. The top committer is `kitlangton` [S1 P].
- **Designed for agents? Partly shown.** The tagline is general: "A stupidly fast language for building anything" [S2 M]. The repository's `AGENTS.md` requires formatting, diagnostic and syntax changes to be tested on agent evals [S11 P]. An agent skill ships in every release archive [S5 P]. One tester found no maker statement that it is built for agents [S21 I].

### Q3. Which properties are said to help agents, and what is the evidence?

| Property | Who says so | Best evidence |
|---|---|---|
| Signatures list effects (`needs { .. }`, `fails { .. }`) | Maker [S2 M] | Refusal of undeclared effects reproduced twice [S22 I, S23 I] |
| Fast re-check after a small edit | Maker: about 0.2 s in 3.6M lines [S2 M] | Check 3.5 times faster than Rust, full build a tie, in one small test on 0.0.25 [S23 I]. An HN commenter reads the maker's own benchmark as 9.5 s against Rust's 0.7 s for one kind of build [S24 O] |
| Built-in simulated services (`MemFs`, test clock) | Maker [S2 M] | Removed hand-written fakes. Test code was still about as long as Python's: 107–124 lines against 120 [S21 I] |
| Property tests that shrink and replay | Maker [S2 M] | Shrink from 535 rows to 1 reproduced [S22 I] |
| Runtime checks (overflow, bounds, text cuts) | Maker [S12 M] | Four faulty programs were stopped with file and line named [S20 I] |
| Manual inside the compiler (`blood guide`) | Maker [S2 M] | All 45 builds found it without internet or a pointer [S20 I] |

**Gap:** no source measures fewer defects because of any of these. In S20 the strongest models made no test-visible mistakes in any language, so there was no difference to find.

### Q4. Can models write it?

- **Size of the material:** skill 17,948 bytes, plus four reference files of 94,876 bytes; 15 guide topics of about 2.5 to 8.5 KB each [S13 P].
- **Feedback loop:** `check`, `test`, `lint`, `lsp`, `guide`, `show`, and `--json` output [S13 P]. **No formatter:** the request is open as issue 1166, and a tester got "not implemented yet" on 0.0.27 [S14 P, S21 I].
- **Tests passed, of 426 per model (0.0.25):** Astra 426, Opus 5.6 426, Sol 422, Sonnet 5.5 411, DeepSeek Flash 397. Go, Rust and TypeScript scores were similar [S20 I].
- **Cost:** see the table in 5.1.
- **Bias to weigh:** S20 comes from a company that sells agent-visibility tooling. It shows its method; its raw data is not something I checked.

### Q5. Compared with Python, shell, JavaScript/TypeScript, Rust and Go

| Mistake | Blood | What we already have |
|---|---|---|
| A helper quietly reads a file, the clock or the network | Refused at compile time unless declared [S15 P, S22 I] | Python, shell and Node run it silently (N). Ruff can ban named modules but has no allow-list option for exceptions [S31 P]. Deno blocks access at run time for the whole process, and can limit it to a path [S30 P] |
| Limiting file access to one folder | **Not possible:** `Fs` is all or nothing (issue 13121) [S14 P] | Deno path flags [S30 P]; OS sandbox profiles (N) |
| Undeclared failure | Refused, `unhandled_failure` [S15 P]; but see the open `catch` bug in Q11 | Rust `Result`, Go `err` plus linters (N) |
| Silent integer overflow | Traps by default [S12 P] | Python integers don't overflow; Rust release builds wrap by default (N) |

- Rust and Go do not track effects in signatures (N).
- The effect check is a **compile-time rule, not a sandbox** [S16 P]. It complements a sandbox and does not replace one.

### Q6. Releases and stability

- Ten releases in eight days, v0.0.19 to v0.0.28 [S5 P].
- Stated promise: "no backward compatibility before 1.0" [S2 P].
- **Recent breaks:** 0.0.27 removed 41 signatures and changed 297, and also listed silent behaviour changes. 0.0.28 removed 4 and changed 3 [S17 P].
- Migration help exists: `blood rewrite --to` and an `UPGRADE.md` for each release [S17 P].
- **Separate specification?** I found an ownership rules document but no full language specification or grammar document [S13 P, by search of the docs].

### Q7. Maintainers, funding, activity

- One company. Commits are concentrated: 4,505 by the first contributor, 980 by the second [S1 P].
- Outside pull requests are not accepted [S18 P].
- Issues: 3,939 open and 2,108 closed. From 12-27 to the reading, 2,538 were opened and 859 closed, so the backlog is growing [S14 P].
- Of the 100 most recently closed bugs, half were closed within 3.5 hours and 90% within 16 [S14 P]. This sample leaves out everything still open.
- **Gap:** I found no statement on funding for the language, governance or long-term support.

### Q8. Licence

- MIT, "Copyright (c) 2026 Anomaly" [S4 P]. Third-party parts I read are under Apache-2.0, BSD, MIT, Unicode and FDLIBM terms [S4 P].
- CONTRIBUTING mentions no contributor agreement; outside code isn't accepted anyway [S18 P].
- **Gap:** no trademark policy seen.

### Q9. Linux toolchain

- Details for stage B are in section 4.
- **Signed?** GitHub holds a release attestation that ties the tag to the asset digests (type `release/v0.2`). It is **not** a build-provenance statement: it names no builder or workflow [S6 P].
- **Reproducible?** Not established. Reproducibility requests are open (issues 277 and 13577) [S14 P].
- **Trust root:** the compiler is built with the previous release's binary (v0.0.27) [S8 P]. A third party reports a from-source bootstrap of v0.0.19, and another user confirms a route to v0.0.22. I saw none for v0.0.28 [S14 I].
- **Unread remote script?** Not needed. The installer is a readable shell script that checks SHA-256, and there is a manual recipe [S7 P].
- **Network and telemetry:** "sends no usage data and never checks for updates by itself" [S2 M]. It can download another compiler version when a project pins one, and it fetches packages. Off switches are in section 4 [S7 P].

### Q10. Ecosystem

- No central registry. Packages come from the compiler's own repository (128 in 0.0.27) or from Git [S17 P, S19 P].
- std covers files, processes, JSON and standard I/O; `http` and `sql` are first-party packages [S13 P, S19 P].
- C is callable through `ffi`, and Blood can emit C libraries [S8 P]. **Gap:** I found no direct Python or Rust bridge; it would go through C.
- Editors: VS Code, Zed, Neovim, Sublime Text; also a Tree-sitter grammar [S13 P].
- CI: an official `setup-blood` GitHub Action [S9 P]. **Container image:** none found in the project's docs [S13 P, by search].

### Q11. Known problems

Open issues on 2026-12-31 by label: 6 P0, 287 P1, 18 miscompile, 29 crash, 3 data loss [S14 P].

Flaws most relevant to a small command-line trial:

| Issue | Flaw | Status on v0.0.28 |
|---|---|---|
| 5452 (P0) | In a function that returns `Result`, `?` on a `Result` inside `try`/`catch` can skip the `catch` and leave the function. `blood check` says ok. | **Reproduced on x86-64 Linux** with the official archive, in debug and release builds [S14 I]. A draft fix, PR 5557, is open |
| 917 (P0) | In `f(v, g(mut v))`, `f` sees the changed `v`. `blood check` says ok. | Reproduced on Windows; first reported on Linux [S14 I] |
| 4859 (P1) | A workspace package that leaves out `caps` gets full host access, even when its user grants `caps: []`. | Reported on 0.0.22; a draft fix, PR 4938, is open; **not confirmed on 0.0.28** [S14 I] |
| 9122 | `blood pkg info` prints `caps: []` for a package that in fact has everything. | Seen on 0.0.25; **not confirmed on 0.0.28** [S14 I] |
| 10558 | The same file descriptor can be wrapped twice, so a write can land in the wrong file. | Reproduced on Windows on a later version than the report [S22 I] |
| 5652 (P0) | Wrong result from `?` in closures. | Now refused at check time instead (Windows) [S14 I] |

- **Advisories:** 28 published from 12-25 to 12-30, 13 of them high. Every one lists a patched version of 0.0.27 or earlier [S10 P]. Several were use-after-free in safe code, and four concerned the permission system itself.
- **The maker agrees:** the ownership checker "still accepts some unsafe programs", and crypto and TLS are unaudited [S16 P].
- **Platforms:** no native toolchain for musl/Alpine; Windows is experimental [S8 P, S9 P].

**Critics, and whether they are right**

| Criticism | Assessment |
|---|---|
| Very large, AI-written, not independently verifiable [S24 O] | The 3.6M-line figure is the maker's. I found no independent audit. The project's own warnings support caution [S16 P]. |
| Speed claims are misleading; timings are very short [S24 O] | Partly supported: S23 found full builds tied with Rust. Speed doesn't matter for our purpose. |
| You must trust a prebuilt binary [S24 O] | Correct for v0.0.28 as far as I found. |
| The company may lose interest [S24 O] | Can't be judged. Activity is high today. |

### Q12. Default powers, and does building run untrusted code?

- `main` and tests may connect code to the real host. Helpers must declare what they use [S15 P].
- **Local packages:** leaving out `caps` allows everything. **Fetched packages** get nothing unless granted [S16 P, S19 P].
- `allow_ffi: true` is trusted native code, "not a sandbox" [S16 P].
- Building isn't supposed to run a project's code, apart from compile-time code in a limited virtual machine. Four advisories broke this or a related build-time limit; all are fixed by 0.0.24 [S10 P].
- `blood test` does run the project's code, so it belongs in the container (N).

### Q13. Which classes of work fit?

Based on a read-only look at this repository's tooling and experiments. The fit judgements are mine (N).

| Class | Today's pain | What would change | Gain | Risk |
|---|---|---|---|---|
| Small CLIs that decide something from JSON | Decision code can quietly read files, clock or environment | The decision core declares no effects | **Best fit** | Error-path bug 5452 |
| Hooks | Run often, with the agent's full rights | Compiled, effects visible in review | Medium | Early compiler on a sensitive path |
| Skill helper code | Must run on many machines | Needs a built binary for each platform | Low | Distribution |
| Glue and CI scripts | Mostly run other programs | Everything needs `Process` | Low | More code than shell |
| State and retry logic | Hard to test time and crashes | Test clock, simulated files, replay | Medium | Larger job, higher premium |
| Long-running network services | Credentials, TLS, uptime | Unaudited TLS, weekly breaks | None now | High |

### Q14. Adoption cost

- **Agents:** the 18 KB skill or the built-in guide. Giving the full docs up front made no clear cost difference in nine builds [S20 I].
- **CI:** Clang, the GCC runtime files and a roughly 150 MB download [S5 P, S8 P, S14 I].
- **Scanners:** neither CodeQL's nor Semgrep's language list includes Blood [S32 P, S33 P]. A third-party scanner exists, `hashgraph-online/blood-scanner` [S1 P]; I did not assess it.
- **GitHub** does not yet recognise the language; the request is open [S34 P].
- **Gap:** I found no statement from CodeRabbit or Greptile on Blood. They may still comment on it as plain text (N).

### Q15. Back-out cost

- For an isolated directory: delete it. Nothing else would depend on it (N).
- For real use: a rewrite, since no tool converts Blood to another language that I found. `--emit ir` gives LLVM code, not maintainable source [S8 P].
- If the project stops: the MIT source and the pinned archive remain, but fixes would be ours to make (N). Only the latest release and `dev` get security fixes [S16 P].

### Q16. Who is talking, and with what interest?

| Who | Where and when | Interest |
|---|---|---|
| Anomaly staff | Site, GitHub, interviews; since November | Maker; promotes its own agent product, OpenCode |
| Hacker News | 12-14 (62 points) and 12-22 (652 points, 326 comments) [S24 O] | Mixed |
| Armin Ronacher | Essay, 12-13 [S25 X] | Independent; unsure people will care about a language built by agents |
| DevTune, StevenPG, Broikos, Capital & Compute | 12-29 and 12-30 [S20–S23] | DevTune sells related tooling; the others publish blogs |
| Sulat | 12-15 to 12-24 [S26 X] | Discloses being an OpenAI, Firecrawl and Devin ambassador |

I read about the first quarter of the 12-22 thread, then only comments matching critical keywords. Treat my summary of it as a sample.

### Q17. Candidates for one small trial, ranked

All would sit in one new directory beside the existing code, replace nothing and be removed by deleting that directory.

1. **JSON decision checker.** Reads a request on stdin and prints an allow/deny decision with reasons as JSON. The core declares no effects.
   - *Shows:* whether a planted hidden effect is refused, and what that costs.
   - *Measure:* the same acceptance tests against a Python version, same model and budget; tokens, cost and rounds; planted-mistake results in both.
2. **Retry and state-file logic with simulated time and files.**
   - *Shows:* whether built-in simulation finds ordering bugs that hand-written fakes miss.
   - *Measure:* seeded bugs found, lines of test code. More work, and the job queue was the costliest program in S20 (2.6 times).
3. **Read-only file-tree report.**
   - *Shows:* that code declared read-only by our own wrapper can't write. Weaker, because `Fs` can't be limited to a folder.

## 4. For stage B

**Version to assess: v0.0.28**, commit `c3b7430d145ebedb7248e0b92a86780d14c8c211`, published 2026-12-30T09:29:24Z, marked immutable [S5 P].

| Item | Value |
|---|---|
| Archive | `blood-0.0.28-linux-x86_64.tar.gz` |
| URL | https://github.com/anomalyco/blood/releases/download/v0.0.28/blood-0.0.28-linux-x86_64.tar.gz |
| Download size | 149,681,457 bytes |
| SHA-256 | `6722f48ec0407017595c0539682077132385607710f1657e3766884a6483365b` |
| Checksum file | `SHA256SUMS.txt`, SHA-256 `4aeba791cf32f29ca111e3b9774d04d0cbb91a7f79244fd4e271384c8a890150` |
| Installed size | 238 MB, reported for 0.0.25 on a Mac [S23 I]. **No figure published for Linux** |
| Repository size | about 270 MB by GitHub's own figure, history included [S1 P] |
| Source-build size and time | **None published** |

- **Obtain:** download, compare the SHA-256 with the value above, unpack. No account needed [S7 P]. The archive holds `blood`, `blood-dev`, a sealed `std-store/` and the agent skill.
- **Host needs:** glibc 2.27 or newer (not Alpine), Clang 16 or newer, a CPU with AVX2 [S7 P, S8 P]. Also install `gcc` (or its runtime files) and the C library headers: with Clang alone, linking failed in issue 2551, still open [S14 I].
- **Keep it offline:** `BLOOD_TOOLCHAIN=local`, `BLOOD_TOOLCHAIN_AUTO=0`, `BLOOD_OFFLINE=1`, and `--frozen`. Run the container with no network after the fetch, so this is enforced and not just requested.
- **Cache:** in `~/.cache/blood`, trimmed only above 10 GiB. Set `BLOOD_CACHE_MAX_GB` lower [S8 P].
- **Building from source:** `tools/build-linux-compiler-release.sh`, starting from the v0.0.27 binary (SHA-256 `cf8ed8424b7a6bf28425c3464ba9f4d4c005bd0a3c424a14df612ece0e28878a`) [S8 P, S17 P]. This adds little trust because it still starts from a project binary, so I suggest the verified archive.
- **Test sample:** the release archive carries std in compiled form. Running the project's own tests needs the source at the same commit (N, from the archive listing).
- **Check first on the day:** whether v0.0.29 is out, and issues 5452, 917 and 4859.

## 5. For stage C

### 5.1 Property to test: declared effects

**The mistake.** A function that should only compute something also reads a file, the clock, the environment or the network, or starts a process. An agent adds this easily, for example a "helpful" config lookup inside a decision function. Python, shell and JavaScript run it with no complaint, and a reviewer must spot it.

**What Blood does.** The function doesn't compile until its signature says `needs { std.sys.Fs }` or similar, and the same goes for its callers, up to the one that provides the service [S15 P]. The effect then shows in the diff. Two independent testers saw this refusal [S22 I, S23 I].

**Limits to build into the test**

- Set `caps: []` explicitly in **every** package. Leaving it out means full access, and issue 4859 lets that pass the caller's limit.
- A function that already declares `Fs` can touch any file.
- Native code through `allow_ffi` is outside the check.
- Compare against Python with a Ruff import ban plus the sandbox we already use, or condition 6 isn't really tested.

**Expected cost, from independent tests**

| Test | Blood's cost against others |
|---|---|
| S20, larger programs, 0.0.25 | 1.3 to 1.9 times Go/Rust/TypeScript by model; Opus 1.7 |
| S20, three much smaller programs, cheaper models | **2.8 times** |
| S21, 36 runs with Sonnet 5.6, 0.0.27 | $0.40 against Python $0.16 and Rust $0.17, so about **2.5 times Python** |
| S27, two tasks | 2.31 times Rust [X] |

Our three programs are small, so expect the upper end.

### 5.2 Define "round" before starting

Compiler runs per Blood build in S20: Opus 5.6 averaged 11 with 25% failing, and Astra 29 with 27% failing. That is roughly 3 and 8 failed runs per build (my arithmetic). Those programs were larger than ours, but if every failed `blood check` counts as a round, the limit of five could fail a model that would otherwise succeed. Fix the definition in writing first.

### 5.3 What the three programs need

| Program | Public documentation |
|---|---|
| All | https://blood-lang.org/llms.txt; `skills/blood/SKILL.md`; `docs/guide/language.md`; `docs/guide/traps.md` |
| 1. Pure function with tests | `docs/guide/testing.md`; `docs/guide/ownership.md` |
| 2. CLI: input, errors, JSON | `skills/blood/examples/cli/`; `skills/blood/examples/io.blood`; https://blood-lang.org/derive-cli.blood.txt; https://blood-lang.org/derive-json.blood.txt; error section of `docs/guide/effects.md` |
| 3. Declared effects | `docs/guide/effects.md`; `docs/guide/packages.md` (`caps`); `skills/blood/examples/memfs.blood` |

- Read them at the pinned tag: `https://github.com/anomalyco/blood/blob/v0.0.28/<path>`.
- Program 2 is the one exposed to issue 5452. Include a test in which an error must reach its `catch`.
- For program 3, plant the same hidden effect in the Blood and Python versions and record what catches it.

## 6. What remains unknown

1. Whether the toolchain works in our container, and its real disk use on Linux.
2. Whether a model stays within five rounds on our programs.
3. Whether the effect check catches anything for us that a lint rule plus a sandbox would miss.
4. Whether issues 4859 and 9122 still apply to v0.0.28.
5. Funding, governance and trademark policy.
6. Whether hosted review apps give useful reviews of Blood code.
7. Whether v0.0.28 can be built without a project binary.

## 7. Sources

All read 2026-12-31.

| ID | Source |
|---|---|
| S1 | https://github.com/anomalyco/blood (repository, contributors, comparison and search data through the GitHub API) |
| S2 | https://github.com/anomalyco/blood/blob/v0.0.28/README.md and https://blood-lang.org |
| S3 | https://github.com/jkindrix/blood |
| S4 | https://github.com/anomalyco/blood/blob/v0.0.28/LICENSE and https://github.com/anomalyco/blood/blob/v0.0.28/THIRD-PARTY-NOTICES.md (lines 1–120) |
| S5 | https://github.com/anomalyco/blood/releases/tag/v0.0.28 and https://github.com/anomalyco/blood/releases |
| S6 | https://api.github.com/repos/anomalyco/blood/attestations/sha256:6722f48ec0407017595c0539682077132385607710f1657e3766884a6483365b |
| S7 | https://blood-lang.org/install.sh (read as text, not run) and https://github.com/anomalyco/blood/blob/v0.0.28/skills/blood/SKILL.md |
| S8 | https://github.com/anomalyco/blood/tree/v0.0.28/docs (`compiler-workflow.md`, `blood-defaults.md`, `targets.md`, `releasing.md`) and https://github.com/anomalyco/blood/blob/v0.0.28/.github/release/seed.json |
| S9 | https://github.com/anomalyco/blood/blob/v0.0.28/docs/targets.md and https://github.com/anomalyco/blood/blob/v0.0.28/docs/releasing.md |
| S10 | https://github.com/anomalyco/blood/security/advisories |
| S11 | https://github.com/anomalyco/blood/blob/v0.0.28/AGENTS.md |
| S12 | https://github.com/anomalyco/blood/blob/v0.0.28/docs/guide/traps.md |
| S13 | https://github.com/anomalyco/blood/tree/v0.0.28/skills/blood, https://github.com/anomalyco/blood/tree/v0.0.28/docs/guide and https://github.com/anomalyco/blood/blob/v0.0.28/editors/README.md |
| S14 | https://github.com/anomalyco/blood/issues, each issue at `/issues/<number>`: 277, 917, 1166, 2551, 4859, 5452, 5652, 9122, 10558, 13121, 13577. Counts are P. Reproductions by outside users are I |
| S15 | https://github.com/anomalyco/blood/blob/v0.0.28/docs/guide/effects.md |
| S16 | https://github.com/anomalyco/blood/blob/v0.0.28/.github/SECURITY.md |
| S17 | https://github.com/anomalyco/blood/blob/v0.0.28/releases/v0.0.27.md and https://github.com/anomalyco/blood/blob/v0.0.28/releases/pending/v0.0.28.md |
| S18 | https://github.com/anomalyco/blood/blob/v0.0.28/CONTRIBUTING.md |
| S19 | https://github.com/anomalyco/blood/blob/v0.0.28/docs/guide/packages.md |
| S20 | https://devtune.ai/blog/blood-coding-agents-study (2026-12-30; Blood 0.0.25) |
| S21 | https://stevenpg.com/posts/blood-vs-rust-go-python-java/ (2026-12-30; 0.0.27); code at https://github.com/StevenPG/DemosAndArticleContent |
| S22 | https://broikos.gr/blog/blood-programming-language (2026-12-30; 0.0.28, Windows) |
| S23 | https://capitalandcompute.net/blog/blood-programming-language-tested/ (2026-12-29; 0.0.25, Mac) |
| S24 | https://news.ycombinator.com/item?id=51013015 (read in part) and https://news.ycombinator.com/item?id=50883381 |
| S25 | https://lucumr.pocoo.org/2026/12/13/a-language-for-nobody/ (seen through summaries) |
| S26 | https://news.sulat.com/2026/12/15/language-for-nobody, https://news.sulat.com/2026/12/23/blood-compiler/ and https://news.sulat.com/2026/12/24/kit-langton-blood-interview/ (excerpts) |
| S27 | https://dev.to/rumendimov/blood-vs-rust-i-tested-opencodes-new-ai-first-language-in-claude-code-tokens-speed-traps-1am9 (excerpt) |
| S30 | https://github.com/denoland/docs/blob/main/runtime/reference/permissions.md |
| S31 | https://github.com/astral-sh/ruff/blob/main/crates/ruff_workspace/src/options.rs and https://github.com/astral-sh/ruff/blob/main/crates/ruff_linter/resources/mdtest/flake8-tidy-imports/banned-api.md |
| S32 | https://codeql.github.com/docs/codeql-overview/supported-languages-and-frameworks/ |
| S33 | https://semgrep.dev/docs/supported-languages |
| S34 | https://github.com/github-linguist/linguist/pull/8427 |
