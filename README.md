# Chromium Workloads

This is the source for the [chromium workloads page](https://chromium-workloads.web.app/).
We keep copies and versions of common press benchmarks and other statically
hosted workloads here.

Workloads might have custom licenses that can be found in their respective
folders.

It consist of 3 parts:
- The [workloads.json](./public/workloads.json) description file with all
   workloads.
- Workloads (e.g. existing press benchmarks) in the [public](./public) folder.
- The html / javascript code to display the data from workloads.json.

## Workloads

If possible workloads are [DEPS](./DEPS)-rolled from single-version branches.
on forked repositories on <https://chromium.googlesource.com>.

LICENSEs are part of the respective workloads or workload versions.

### Sources
 - Speedometer is pulled DEPS-rolled from a
   [chromium git mirror](https://chromium.googlesource.com/external/github.com/WebKit/Speedometer/).
 - Motionmark versions are manually copied from the
   [github repository](https://github.com/WebKit/Motionmark/).
 - JetStream versions are manually coped from the
   [webkit repository](https://github.com/WebKit/WebKit/tree/main/PerformanceTests/).

## Setup ⚒️
```
mkdir web-workload && cd web-workload;

# Checkout using depot_tools's fetch command:
fetch web-workload;
cd web-workload

# Setup firebase login:
# - Install the firebase cl: https://firebase.google.com/docs/cli#install_the_firebase_cli
# - Setup firebase:
./setup.sh
```

## Deployment 🚀

[chromium-workloads](https://chromium-workloads.web.app) is hosted on
[firebase](https://firebase.google.com/).
- Use [`stage-main.sh`](./stage-main.sh) to stage a testing version for the
  main page on temporary domain (can be used for testing freely)

### Danger Zone 😱
- Use [`deploy-main.sh`](./deploy-main.sh) for the main page on
  <https://chromium-workloads.web.app/>,
- Use [`deploy-subdomains.sh`](./deploy-subdomains.sh) for the
  `chromium-workloads-${INDEX}.web.app>` subdomains.

### Update and Redeployment
- `git pull`
- `gclient sync`
- Testing:
  - `./stage-main.sh`
  - Quickly manually very that main page and benchmark versions load
    correctly.
  - Run the latest tracked benchmark versions.
- Deployment:
  - Deploy using `./deploy-main.sh`
  - Also deploy the subdomain hosting `./deploy-subdomains.sh`

### Emergency Rollback 😰
In case of a broken deployment we can manually restore an old version via the
[firebase console](https://firebase.corp.google.com/u/0/project/chromium-workloads/hosting/sites/chromium-workloads).
![firebase console](help/firebase_console_restore.png)
- Open the [firebase console](https://firebase.corp.google.com/u/0/project/chromium-workloads)
- Open "Hosting"
- "View" main "chromium-workloads" site
- "Restore" one of the "Previous releases"

### Cloud Build Staging & Integration Testing ☁️
A daily Cloud Scheduler job runs [`cloudbuild.yaml`](./cloudbuild.yaml) as a
source-less build that deploys the tip of `main`. The build can also be started
manually; it always fetches `main` itself, so no local checkout is uploaded:
```bash
# Deploy to the 'autodeploy' preview channel and run integration tests
gcloud builds submit --no-source --config=cloudbuild.yaml --project=chromium-workloads

# Or deploy to the preview channel, test, and promote to live (browserben.ch) if tests pass:
gcloud builds submit --no-source --config=cloudbuild.yaml --project=chromium-workloads \
  --substitutions=_PROMOTE_TO_LIVE=true,_DEPLOY_SUBDOMAINS=true
```
The pipeline automatically:
1. Fetches `main` and exits early if live already serves that commit
   (use `_FORCE=true` to redeploy)
2. Syncs all submodules (`Speedometer`, `JetStream`, etc.)
3. Builds compiled workloads (`build.py`)
4. Deploys to the temporary test preview channel (`autodeploy`)
5. Runs `test-deployment.py` with Crossbench and headless Chrome
6. Deploys the subdomain sites and promotes the tested version to live
   (`https://browserben.ch/?ben=1`) only if tests succeed (when
   `_PROMOTE_TO_LIVE=true` and `_DEPLOY_SUBDOMAINS=true`).

To test without touching production, stage an unmerged change with
`--substitutions=_REF=refs/changes/NN/CL/PS,_CHANNEL=ref-CL-PS`, or rehearse a full deploy on a
scratch Hosting site with `--substitutions=_SITE=<scratch-site>,_PROMOTE_TO_LIVE=true`.
Only `main` is ever promoted to `chromium-workloads`, and the subdomain sites are
only deployed together with it.
Only use `_REF` on changes you have reviewed: their build and test code runs with
the build's deploy credentials.

The step logic lives in [`cloudbuild/`](./cloudbuild) and always runs from a
fresh checkout of official `main`, even for `_REF` builds, so unreviewed changes
to these scripts never run with deploy permissions.
