# Security fix: path traversal in the month-end file download

The flaw was seeded on purpose, to show how it is found, proved and fixed. It was never deployed.

| | |
|---|---|
| Weakness | CWE-22, path traversal |
| Where | `GET /month-end/{period}/files/{name}` in `src/inkwell/api.py` |
| Impact | Anyone who could call the endpoint could read any file the API process can read |
| Introduced | commit "Add download endpoint for month-end files" |
| Fixed | commit "Fix path traversal in month-end downloads" |

## The flaw

```python
path = engine.output_dir(period) / name
if not path.is_file():
    raise HTTPException(404, "no such file")
return FileResponse(path)
```

`name` comes from the URL. `..` steps out of the period's folder, and an absolute path replaces the folder completely.
The URL needs an encoded slash (`..%2f`), because clients tidy up a plain `../` before sending it.

## Proof

`tests/test_security.py` puts a file outside the folder and asks for it in five ways. Before the fix, all five got it:

```text
FAILED tests/test_security.py::test_path_traversal_is_refused[..%2f..%2foutside.txt]
FAILED tests/test_security.py::test_path_traversal_is_refused[%2e%2e/%2e%2e/outside.txt]
FAILED tests/test_security.py::test_path_traversal_is_refused[statements%2f..%2f..%2f..%2foutside.txt]
FAILED tests/test_security.py::test_path_traversal_is_refused[..%5c..%5coutside.txt]
FAILED tests/test_security.py::test_absolute_path_is_refused - assert 200 == 404
```

That run was on Windows. The backslash case (`%5c`) only works as an attack there.

## The fix

```python
root = engine.output_dir(period).resolve()
path = (root / name).resolve()
if not path.is_relative_to(root) or not path.is_file():
    raise HTTPException(404, "no such file")
```

The path is resolved first, so `..`, absolute paths and symlinks are already worked out when it is compared with the
folder. Searching the name for `..` would miss absolute paths and symlinks. The answer is the same 404 as for a missing
file, so it does not reveal what exists elsewhere.

After the fix all five requests get a 404 and a normal download still works.

## Other layers

- `period` must match `20YY-MM`, so it cannot carry a path.
- The endpoint needs the API key when `INKWELL_API_KEY` is set.
- The container runs as a non-root user with a read-only file system, which limits what a similar flaw could reach.
