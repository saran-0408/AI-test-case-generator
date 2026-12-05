# AI Test Case Generator

A Flask web app that reads Python source code, analyses it with the `ast` module,
generates unit tests (pytest or unittest), runs them in a sandbox and produces a
downloadable report.

## 1. Installation

You need Python 3.10 or newer.

```bash
cd AI-Test-Case-Generator
python -m venv .venv
# Windows:      .venv\Scripts\activate
# macOS/Linux:  source .venv/bin/activate
pip install -r requirements.txt
```

## 2. Choose how tests are executed

Running someone's code is risky, so execution is **off** until a sandbox is chosen.

### Option A: Docker sandbox (recommended)

Install and start Docker, then:

```bash
docker build -t ai-testgen-sandbox sandbox/
python app.py
```

Tests run in a throw-away container with no network, a read-only file system,
no Linux capabilities, a non-root user, and CPU, memory, process and time limits.

### Option B: Local restricted process (no Docker)

```bash
python app.py --local-sandbox
```

Tests run in a separate Python process with a clean environment, a temporary folder,
time limits, and an audit hook that blocks network, new processes and outside file
access (plus memory/CPU limits on Linux and macOS).

**This is not a true security boundary.** The code still runs on your computer.
Use it only for code you wrote or trust, such as the samples.

Open **http://127.0.0.1:5000**. The server only listens on your own computer.
Do not expose it to a network: it has no user accounts.

## 3. How to use

1. **Code Editor**: upload a `.py` file, paste code, or load a sample.
2. **Code Analysis**: view functions, signatures, types, returns, paths and mocks.
3. Pick pytest or unittest and click **Generate test cases**.
4. **Generated Tests**: review cases, test data and code, then **Run tests in sandbox**.
5. **Execution Results**: passed, failed and error messages.
6. **Test Reports**: function-wise results, downloads in HTML, CSV and JSON.

## 4. Sample programs (`samples/`)

| File | Shows |
|---|---|
| `calculator.py` | Two planted bugs (divide by zero, empty list), guard clauses, docstring example |
| `string_tools.py` | Strings, boundary limits, a class. `reverse_words` fails on `None` and numbers |
| `external_services.py` | Automatic mocking of `requests`, `open`, `input`, `random` |

## 5. How tests are decided

| Source | Expected result |
|---|---|
| Docstring example `>>>` with literal values | Exact value |
| Leading `if condition: raise X` that is true for the input | Raises `X` |
| Normal and boundary inputs | No undeclared exception; matches a simple return annotation |
| Invalid inputs (`None`, wrong type) | Accepted, or rejected with `TypeError`, `ValueError` or a declared exception |

A **failed** test means "look here": it is either a real bug or an input your function
never promised to support.

**Limitation:** the tool cannot know what your function *should* return. Apart from
docstring examples, it does not check that results are mathematically or logically
correct. Add `>>>` examples, or edit the downloaded tests, for that.

## 6. The AI / ML part

- **Machine learning** (`backend/type_model.py`): character n-gram TF-IDF and logistic
  regression (scikit-learn) predict a parameter's type from its name when there is no
  annotation, default or usage clue. It is trained on a small hand-written list, and
  5-fold cross-validation accuracy is only about 59% (six classes). Add type hints
  for the best tests, or extend `TRAINING_DATA` to improve it.
- **Simple NLP** (`backend/function_analyzer.py`): pattern matching on docstrings finds
  documented exceptions and rules such as "must be positive" or "non-empty".
- Test generation itself is rule-based. No large language model or API key is used.

## 7. Project structure

```
app.py                     Flask server and API
backend/
  code_parser.py           validation and AST parsing
  function_analyzer.py     types, returns, execution paths, docstrings
  type_model.py            scikit-learn type predictor
  boundary_testing.py      normal, boundary and invalid test data
  mock_generator.py        external dependencies and unittest.mock patches
  test_generator.py        test cases and pytest / unittest code
  safety.py                static safety check before execution
  test_executor.py         sandbox selection and execution
  sandbox_runner.py        runs inside the sandbox
  report_generator.py      HTML, JSON and CSV reports
frontend/                  index.html, dashboard.html, style.css, script.js
sandbox/Dockerfile         sandbox image
samples/                   example programs
tests/                     tests for this project
uploads/ generated_tests/ reports/   created data
```

## 8. API

| Method and path | Purpose |
|---|---|
| `POST /api/upload` | multipart `file`, or JSON `{code, filename}` |
| `GET /api/analyze/<id>` | analysis |
| `POST /api/generate` | JSON `{id, framework}` |
| `POST /api/execute` | JSON `{id, framework}` |
| `GET /api/report/<id>/<html,csv,json>` | download |
| `GET /api/status`, `GET /api/samples` | dashboard data |

## 9. Testing this project

```bash
python -m pytest tests
```

These tests use the local sandbox mode.

## 10. Limitations

- One file at a time, up to 100 KB. Nested functions and private methods are not tested.
- Non-standard-library imports are replaced by mocks, so code that depends on a
  library's real behaviour (for example numpy) will not be meaningfully tested.
- Some constructs (`eval`, `getattr`, dunder access and similar) block execution.
- Classes needing complex constructor objects may produce failing tests.
- Bootstrap loads from a CDN; without internet the app still works with its own styles.

## 11. Troubleshooting

| Problem | Fix |
|---|---|
| "No sandbox is available" | Build the Docker image, or use `--local-sandbox` |
| Port 5000 in use (common on macOS) | `python app.py --port 5001` |
| `ModuleNotFoundError` | Activate the virtual environment and reinstall requirements |
