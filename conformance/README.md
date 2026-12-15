# Conformance bench

This folder runs the relying party (RP) plans of the [OpenID Foundation conformance suite](https://gitlab.com/openid/conformance-suite) against the playground built from this repository.
The CI runs it on pushes and pull requests, in the `conformance` job of `.github/workflows/tests.yaml`.
The job has one run for each plan.
The `check` job needs the job, so a failed plan blocks a merge.

This page is for the maintainers of the playground.
It assumes Docker with Compose, OpenSSL 1.1.1 or later, and basic knowledge of OpenID Connect.
It does not explain the test modules: see the [suite documentation](https://gitlab.com/openid/conformance-suite/-/wikis/home).

## Run the bench

Run the script from the root of the repository:

```bash
conformance/run.sh
```

`just conformance` does the same, and passes its arguments to the script.
Give plan names to run only some plans:

```bash
conformance/run.sh basic refresh-token
```

Without a name, the script runs all of them.
An unknown name prints the usage and exits with 2.

| Name | Suite plan | Client |
|---|---|---|
| `config` | `oidcc-client-config-certification-test-plan` | static |
| `basic` | `oidcc-client-basic-certification-test-plan` | static |
| `basic-dynamic` | `oidcc-client-basic-certification-test-plan` | dynamic registration |
| `formpost-basic` | `oidcc-client-formpost-basic-certification-test-plan` | static |
| `dynamic` | `oidcc-client-dynamic-certification-test-plan` | dynamic registration |
| `refresh-token` | `oidcc-client-refreshtoken-test-plan` | static |

The playground only uses the `code` response type, so the Implicit and Hybrid plans are not run.
The logout plans require a front-channel or back-channel logout URI, and the playground has none, so they are not run either.

The script does these steps:

1. Make a TLS certificate for the suite nginx, into `conformance/tls/`.
2. Build the playground image from the `Dockerfile`, and start the suite, its database, its nginx proxy and the playground.
3. Wait for the suite.
4. Run `driver.py` with the plans you chose, in the `driver` container.
5. Stop and remove the containers.

The script refuses to start when the containers of a previous run still exist, for example after `--keep`.
It prints the command that stops them.

The script exits with 0 only when the results match the expected files.

## How the driver works

The suite plays the provider, and `driver.py` plays the user and the browser.
For each test module of a plan, the driver:

1. Starts the module, and reads the issuer URL that the suite gives to it.
2. Enters this issuer in the playground.
3. Enters the static client of `driver.py`, or registers a client with dynamic registration.
4. Signs in, then does the steps of the plan: call the UserInfo endpoint, refresh the tokens, or sign in again.
   Like a user, it stops at the first error that the playground shows.
   It also stops when the module is finished.
5. Waits for the module to finish.
   A module that does not finish in 30 seconds is stopped, and its result is `INTERRUPTED`.

The driver follows the redirections like a browser.
It also submits the forms that the pages post with JavaScript.
The suite posts the `form_post` responses from its own site, so the driver sends them without the session cookie, as a browser does not send a `SameSite=Lax` cookie on a cross-site POST.
The playground then relays the response from its own site, and the driver submits this form too.

The driver runs in the Compose network, in the `driver` service.
It reaches the playground at `http://playground:4000`, a network alias of the playground, and its redirect URIs are on this address.
The suite reaches the same address, to check the `client_uri`, `policy_uri` and `tos_uri` of a registered client.
The playground port is not published on the host.
The driver and the playground call the suite at `https://localhost.emobix.co.uk:8443`, a network alias of the suite nginx.
The certificate of the suite nginx has no subject alternative name, so `run.sh` makes a new one at each run, in `conformance/tls/`.
The playground and the driver trust it through `REQUESTS_CA_BUNDLE`.
No private key is committed: `conformance/tls/` is ignored by git.

## Read the results

The driver prints one line for each test module, then the unexpected results.
For each unexpected result, it prints a template entry for the expected failures of the plan, the messages that the playground showed, and the error of the driver if any.

The driver also writes these files into `conformance/results/`:

- `<plan>.zip`: the export of the plan from the suite, with the logs of each module.
- `<plan>.jsonl`: one line for each module, with its result, the messages of the playground and the requests of the driver.

Each run removes the previous files, except a run with `--plan`, which adds its modules to them.
When the run fails, the script also saves the logs of the playground and the suite to `conformance/results/compose.log`.
In the CI, when a job fails, it keeps this folder as the `conformance-results-<plan>` artifact.

To read the logs in the suite interface, keep the containers after the run:

```bash
conformance/run.sh --keep
```

Open `https://localhost.emobix.co.uk:8443/`, and accept its self-signed certificate.
The driver prints the link of each plan.
Stop the containers when done:

```bash
docker compose -f conformance/compose.yaml down --volumes
```

## Run modules again in a plan

A certification needs one plan where every module has the expected result.
When a module fails because of a transient error, such as a network error, run it again in the same plan with `--plan`:

```bash
conformance/run.sh --plan <plan id> oidcc-client-test-nonce-invalid
```

The plan ID is in the link that the driver prints for each plan.
Without a module name, the script runs again the modules whose last result is not the expected one, and the modules that never ran.
A module name matches all its variants.
To choose some of them, add their values as the runner of the suite shows them: `oidcc-client-test[response_type=code][response_mode=default]`.
Then the driver compares the results of the whole plan with the expected file, and exports the plan again.

A plan in the local containers only stays after a run with `--keep`.
Without containers, the script exits with 1.
The containers stay after a run with `--plan`, so `--keep` is refused with it.
A published plan cannot change, and the driver refuses it.

The plan can also come from the suite web interface.
The driver finds the plan of the bench by its suite plan name and its variant.
For example, a basic certification plan with a dynamic client is `basic-dynamic`.
A plan with a static client must use the client of the bench, in `STATIC_CLIENT` of `driver.py`.

## Run against a remote suite

`--remote` runs the plans with a remote suite, such as the one of the OpenID Foundation, instead of the containers.
`just conformance-remote` does the same:

```bash
CONFORMANCE_TOKEN=<token> CONFORMANCE_TARGET=https://auth-client.yaal.coop \
  just conformance-remote basic
```

The script then runs the driver on the host, with uv.
These environment variables set the run:

| Variable | Value |
|---|---|
| `CONFORMANCE_SERVER` | URL of the suite. Default: `https://www.certification.openid.net/`. |
| `CONFORMANCE_TOKEN` | API token of the suite. Required. Create one in the suite interface, in the token page of your account. |
| `CONFORMANCE_TARGET` | URL of the playground under test. Required. |
| `CONFORMANCE_ALIAS` | Start of the alias of the plans. Default: `auth-client-playground`. The alias is in the URLs of the suite, so give your own to avoid the plans of other people. |

The playground under test must reach the suite.
With dynamic registration, the suite also checks that the `client_uri`, `policy_uri` and `tos_uri` of the playground answer, so the playground must be public for the `basic-dynamic` and `dynamic` plans.
`--plan` also works with `--remote`.
`--keep` does not.

## Update the expected results

`expected-failures/<plan>.json` lists the known results of a plan other than `PASSED`.
A plan with no entry has no file.
Each entry gives the test module, its variant, the expected result and a `comment` that says why the result happens.
An entry without a variant matches the module in every variant.
The results are `FAILED`, `WARNING`, `SKIPPED` and `INTERRUPTED`.
`REVIEW` counts as passed.

A result that is not in the expected file fails the run.
An entry that no longer happens also fails the run.
The file only lists Authlib and joserfc gaps, limits of the bench, and the features that the playground does not support yet.
Any other failure that comes from the playground gets a fix, not an entry.

When an Authlib or joserfc release fixes a finding:

1. Update the library in `uv.lock`.
2. Run `conformance/run.sh`.
   The driver reports the fixed entries as entries that no longer happen.
3. Remove these entries from the files of `expected-failures/`.
4. Run `conformance/run.sh` again. It exits with 0.

## Update the suite version

The suite tag is the default value of `SUITE_TAG` in `compose.yaml`, in the image of the `server` and `nginx` services.
To try another tag without editing the file, set `SUITE_TAG` in the environment of `run.sh`.

1. List the tags of the suite images:

   ```bash
   curl -s "https://gitlab.com/api/v4/projects/openid%2Fconformance-suite/registry/repositories?tags=true" \
     | python3 -c "import json,re,sys; [print(r['path'], sorted((t['name'] for t in r['tags'] if t['name'].startswith('release-v')), key=lambda n: [int(x) for x in re.findall(r'\d+', n)])[-3:]) for r in json.load(sys.stdin)]"
   ```

2. Pick the newest `release-v*` tag that both `openid/conformance-suite` and `openid/conformance-suite/nginx` have.
3. Set it in the two image names of `compose.yaml`.
4. Compare `compose.yaml` with `docker-compose-prebuilt.yml` of the suite at this tag.
5. Run `conformance/run.sh`, and update the expected files if the new version finds other results.

## Test values

The static client of `driver.py` and its secret are public test values.
Never use them outside this bench.
