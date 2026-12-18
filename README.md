# PolicyEngine API

This is the official back-end service of PolicyEngine, a non-profit with the mission of computing the impact of public policy for the world. <br/><br/>

# Prerequisites

Running or editing the API locally will require a Python virtual environment, either through the Python `venv` command or a secondary package like `conda`. For more information on how to do this, check out the documentation for `venv` [here](https://docs.python.org/3/library/venv.html) and this overview blog post for `conda` [here](https://uoa-eresearch.github.io/eresearch-cookbook/recipe/2014/11/20/conda/).

Python 3.10 or 3.11 is required.

# Contributing

## Choosing an Issue

All of our code changes are made against a GitHub issue. If you're new to the project, go to **Issues** and search for good first issues `label: "good first issue"`.

To prevent confusion, we typically assign contributors, but reserve the right to unassign or reassign if we don't receive any updates on an issue for 3 or more weeks. That said, there is no requirement to be assigned before contributing - if you see an open issue that no one's opened a PR against, it's all yours! Feel free to make some edits, then open a PR, as described below.

## Setting Up

### 1. Clone the repo

```
git clone https://github.com/PolicyEngine/policyengine-api.git
```

To contribute, clone the repository instead of forking it and then request to be added as a contributor. Create a new branch and get started!

### 2. Install uv

Install [uv](https://docs.astral.sh/uv/getting-started/installation/). The
project's dependencies are pinned in `uv.lock`, the same file the Cloud Run
image installs from.

### 3. Install dependencies

```
make install
make setup-env
```

Run `make install` once per clone, and in each new worktree to create its
`.venv`. It turns on the git hooks in `.githooks/`,
which run `make quality` before each `git commit` and each merge commit in
every worktree of the clone (`git config core.hooksPath .githooks`), and runs
`uv sync --frozen --extra dev`, which creates `.venv` with
exactly the versions in `uv.lock` on Python 3.12, the version the Cloud Run
image runs. `make test`, `make test-env-vars`, `make debug-test`, `make debug`,
`make debug-asgi`, `make typecheck-v2` and the towncrier step of
`make changelog` run through `uv run --frozen --extra dev`, so you don't need
to activate `.venv` for them. To run another command in that environment,
prefix it the same way, for example `uv run --frozen --extra dev pytest tests/unit`.

### 3a. Configure environment variables

`make setup-env` creates a local `.env` from `.env.example`. At minimum, local development expects values for:

- `POLICYENGINE_DB_PASSWORD`
- `POLICYENGINE_DB_INSTANCE_CONNECTION_NAME`
- `OPENAI_API_KEY`
- `HUGGING_FACE_TOKEN` (the local PolicyEngine Core compatibility variable;
  managed deployments source it from the purpose-specific GitHub secret
  `PE_UK_PRIVATE_HF_READ_TOKEN`)

The database settings must resolve to an explicit durable development MySQL
database (or an authorized Cloud SQL development target). `FLASK_DEBUG` does
not select or create SQLite, and the application never bootstraps
`policyengine.db`.

If you need a local Google credential file for ADC, uncomment and set:

- `GOOGLE_APPLICATION_CREDENTIALS`

Keep that commented unless you are pointing at a real local credential file.
Deployed Cloud Run revisions use their attached runtime service account instead.

If you are running against an auth-protected simulation gateway outside the managed deploy path, you may also need:

- `SIM_ENTRYPOINT` (`old_gateway_direct` or `cloud_run_simulation_entrypoint`)
- the URL selected by `SIM_ENTRYPOINT`:
  - `OLD_SIMULATION_GATEWAY_URL` for `old_gateway_direct`; or
  - `SIMULATION_ENTRYPOINT_URL` for `cloud_run_simulation_entrypoint`
- `GATEWAY_AUTH_REQUIRED`
- `GATEWAY_AUTH_ISSUER`
- `GATEWAY_AUTH_AUDIENCE`
- `GATEWAY_AUTH_CLIENT_ID`
- one of `GATEWAY_AUTH_CLIENT_SECRET` or `GATEWAY_AUTH_CLIENT_SECRET_RESOURCE`

Managed Cloud Run deployments pass non-secret runtime configuration with
`--set-env-vars` and inject Secret Manager values as environment variables with
`--set-secrets`. The attached runtime service account receives only the secret
access required by the service; secret values are never written into the build
context or image layers.

### 4. Start a server on localhost to see your changes

Run:

```
make debug
```

Now you're ready to start developing!

NOTE: If you are using Airpods or other Apple bluetooth products, you may get an error related to the port. If this is the case, define a specific port in the debug statement in the Makefile. For example:

```
debug:
	FLASK_APP=policyengine_api.api FLASK_DEBUG=1 flask run --without-threads --port=5001
```

If you get a CORS error try:

In api.py, comment out

```
CORS(app)
```

Add

```
CORS(app, resources={r"/*": {"origins": "*"}})
```

A simple API get call you can send in Postman to make sure it is working as expected is:

```
http://127.0.0.1:5001/us/policy/2
```

### 5. To test in combination with policyengine-app:

1. In policyengine-app/src/api/call.js, comment out

```
const POLICYENGINE_API = "https://api.policyengine.org";
```

And add

```
const POLICYENGINE_API = "http://127.0.0.1:5001" (or the relevant port where the server is running)
```

2. Start server as described above
3. Start app as described in policyengine-app/README.md

NOTE: Any output that needs to be calculated will not work. Therefore, only household output can be tested with this setup.

### 6. Testing calculations

Redis is required for API cache paths, including budget-window economy requests. The budget-window endpoint uses Redis for completed-result caching and in-flight batch deduplication; if Redis is unavailable, completed results are recoverable misses while ownership and deduplication operations fail closed instead of launching duplicate work.

To test anything that utilizes Redis or the API's service workers (e.g. anything that requires society-wide calculations with the policy calculator), you'll also need to complete the following steps:

1. Start Redis

- Install Redis:

```
brew install redis
```

- Start Redis:

```
redis-server
```

Configure that separate local process explicitly; there is no localhost
fallback:

```sh
export RUNTIME_CACHE_MODE=local
export RUNTIME_CACHE_URL=redis://127.0.0.1:6379/0
export RUNTIME_CACHE_ENVIRONMENT=local-dev
export RUNTIME_CACHE_SERVICE=api
```

Deployed mode instead requires an authenticated `rediss://` URL and the
Memorystore instance CA. Do not use production cache credentials locally.

2. Start the API

Run the below

```
FLASK_DEBUG=1 python -m flask --app policyengine_api.api run
```

The Cloud Run image starts only Gunicorn. Deployed revisions connect to their
environment's managed Memorystore instance and never launch Redis in the
application container.

NOTE: UK calculations need the private UK data, which loads from Hugging Face. Without a `HUGGING_FACE_TOKEN` that can read `policyengine/policyengine-uk-data-private` and `policyengine/populace-uk-private`, they fail when the dataset downloads. See `docs/engineering/uk-private-hugging-face-credential.md`.

## Testing, Formatting, Changelogging

You've finished your contribution, but now what? Before opening a PR, we ask contributors to do three things.

### Step 1: Testing

To test your changes against our series of automated tests, run

```
make debug-test
```

NOTE: Running the command `make test` will fail, as this command is utilized by the deployed app to run tests and requires passwords to the production database.

We require that you add tests for any new features or bugfixes. Our tests are written in the Python standard, [Pytest](https://docs.pytest.org/en/7.1.x/getting-started.html), and will be run again against the production environment, as well.

### Step 2: Formatting

In addition to the tests, we check the code with ruff, Import Linter, mypy and the repository's quality guards, so before opening a pull request, Step 2 is to run

```
make quality
```

This applies ruff's fixes, then runs the checks the pull request's `Quality checks` job runs, apart from the rules registry tool's own tests. Commit the fixes it makes.

### Step 3: Changelogging

Finally, we ask contributors to make it clear for our users what changes have been made by adding a changelog fragment. Every PR adds at least one: a file directly in `changelog.d/`, named `changelog.d/<name>.<type>.md`, that says in a sentence or two what changed.

- `<type>` is `breaking`, `added`, `changed`, `fixed` or `removed`. It sets the version bump: `breaking` raises the major version, `added` and `removed` the minor version, and `changed` and `fixed` the patch version.
- `<name>` is letters and digits, in groups joined by single dots, hyphens or underscores, such as the issue number.

```
echo 'Report when the deployed version went live.' > changelog.d/4083.added.md
```

The `Check changelog fragment` PR job fails unless your PR adds such a file, and fails on any other file in `changelog.d/`, such as one in a folder (`changelog.d/added/4083.md`) or an empty one. After the PR merges, the release builds the fragments into `CHANGELOG.md` with [Towncrier](https://towncrier.readthedocs.io) and removes them. See [the PR skill](docs/engineering/skills/github-prs.md#changelog-fragments) for the full rule.

## Opening a Pull Request

Now you've finished your contribution! Please open a pull request (PR) from your branch and request review. At times, it may take some time for the team to review your PR, especially for larger contributions, so please be patient--we will be sure to get to it.

In the first line of your PR, please make sure to include the following:

```
Fixes #{issue_number}
```

This makes it much easier for us to maintain and prune our issue board. The `PR description` check fails unless the first line is exactly `Fixes #` followed by the number of an open issue in this repository; see [the PR skill](docs/engineering/skills/github-prs.md#tracking-issues).

Please try to be detailed in your PRs about the changes you made and why you made them. You may find yourself looking back at them for reference in the future, or needing insight about someone else's changes. Save yourself a conversation and write it all in the PR!

Here are some [best practices](https://deepsource.io/blog/git-best-practices/) for using Git.

When you're ready for review, switch the PR from `Draft` to `Ready for review` and add a contributor as a reviewer.

# License

Distributed under the AGPL License. See `LICENSE` for more info.

# Acknowledgements

Thanks to Othneil Drew for his [README template](https://github.com/othneildrew/Best-README-Template).
