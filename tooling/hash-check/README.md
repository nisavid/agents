# hash-check

`hash_check.py` checks whether files still have the SHA-256 hashes you give for
them, and says "can't tell" when it can't.

It needs Python 3.11 or later (Linux; not tried on macOS) and nothing else. It only
reads: it writes no file, opens no network connection, and runs nothing that it
reads.

## Use

```sh
python3 hash_check.py pair FILE HASH
python3 hash_check.py list LIST
```

There are no options.

### `pair`: one file, one hash

HASH is a full hash (64 digits) or a shortened one: `START…`, `START...`,
`START…END` or `START...END`. The answer is one of these:

| Answer | Meaning |
| --- | --- |
| `same` | The file has this full hash |
| `changed` | The file has another hash, which is printed |
| `missing` | There is no such file |
| `unreadable` | It can't be read, is not a regular file, or was being written |
| `matches, shortened (N digits)` | The file's hash fits the N digits given |
| `can't tell` | The shortened hash has fewer than 12 digits, and the file can be read |

### `list`: a list from `sha256sum`

LIST is a file that `sha256sum` wrote, in its default or `--tag` format. Each
line gets one of the answers above. As with `sha256sum --check`, relative names
start at the current folder.

Every line that is not blank must fit the format: a full hash in lower case, as
`sha256sum` writes it, and a name. If one line does not fit, the whole answer is
`can't tell`: the script prints each such line and checks no file. So a note,
even one that holds a few good lines, never passes as a list. Nor does a list
with Windows line ends, zero bytes (`sha256sum --zero`), or a size over 16 MiB.

An empty list is `nothing to check`, never fine. An entry named `-` is
`can't tell`, because it stands for standard input.

## Exit codes

| Code | Meaning |
| --- | --- |
| 0 | Fine: the full hash matches, or every entry of a list does |
| 2 | Wrong use, including a hash in another form or a list that can't be read |
| 3 | Can't tell |
| 4 | Problem found (changed, missing or unreadable), or nothing to check |
| 5 | Matches, shortened |

Code 1 is not used. If the entries of a list get different answers, 4 goes
before 3, and 3 before 0.

## Output

Names and lines are quoted. Control characters and most other invisible ones,
backslashes and double quotes in them are shown as escapes, so they cannot
change the terminal or pass for an answer.

## Test

```sh
python3 tooling/hash-check/test_hash_check.py
git diff --check
```
