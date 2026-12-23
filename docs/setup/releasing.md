# Releasing Lumida (for the maintainer)

A release publishes two things from one git tag. Customers install either one; neither needs the source code or any server of ours.
- **Docker image**, for Intel/AMD and ARM, tagged `<version>`, `<major.minor>` and `latest`:
  - Docker Hub: `rohanch07/lumida` (what `deploy/docker-compose.yml` pulls)
  - GitHub's registry: `ghcr.io/rohanch07/lumida` (the same image)
- **Python package:** `pip install lumida` from PyPI

## One-time setup

### 1. PyPI ("trusted publishing": no password or token stored anywhere)
1. Create an account on https://pypi.org and turn on two-factor login.
2. Check the name is free: https://pypi.org/project/lumida shows "Not Found". If it's taken, change `name` in `pyproject.toml` (e.g. `lumida-data`); the command stays `lumida`.
3. Go to https://pypi.org/manage/account/publishing/ → *Add a new pending publisher*:
   - PyPI project name: `lumida`
   - Owner: `RohanCh07` · Repository: `Lumida`
   - Workflow name: `release.yml` · Environment name: `pypi`
4. On GitHub, go to the repo → *Settings → Environments → New environment* and name it `pypi`. Optionally require your approval before each publish.

### 2. Docker Hub
1. Sign in at https://hub.docker.com (the account whose username the image goes under; the docs and compose file say `rohanch07`. With a different username, change `rohanch07` in `deploy/docker-compose.yml`, `deploy/.env.example`, `deploy/DOCKERHUB.md` and these docs).
2. *Create a repository*: namespace = your username, name `lumida`, visibility **Public**. (The first release would create it anyway, but private on some plans.)
3. Make an access token: avatar → *Account settings → Personal access tokens → Generate new token*. Description `github-release-lumida`, expiration as you like, access **Read, Write, Delete** (Read & Write is enough to publish; *Delete* also lets the release update the repository's description page from `deploy/DOCKERHUB.md`). Copy the token; it's shown once.
4. On GitHub: the repo → *Settings → Secrets and variables → Actions → New repository secret*, twice:
   - `DOCKERHUB_USERNAME` = your Docker Hub username (e.g. `rohanch07`)
   - `DOCKERHUB_TOKEN` = the token from step 3

Without these two secrets a release still publishes to ghcr.io and PyPI; the workflow warns that Docker Hub was skipped.

### 3. The GitHub registry image's visibility
After the first release: GitHub profile → *Packages → lumida → Package settings → Change visibility → Public*. While it's private, only people you give access to can pull it from ghcr.io (Docker Hub isn't affected).

### 4. Licence
Apache 2.0 (`LICENSE`, and `license = "Apache-2.0"` in `pyproject.toml`). Contributions come under the same licence.

## Each release
0. Refresh the image's pinned dependencies and check them: `make lock`, then `make audit` (needs `pip install pip-tools`). Commit `deploy/requirements.lock` if it changed. The image installs exactly these versions, so this is how a release picks up security fixes; Dependabot's weekly pull requests do the same between releases.
1. Set the version in `src/lumida/__init__.py` (e.g. `0.6.0`), commit and push. The workflow refuses a tag that doesn't match it.
2. Tag and push:
   ```bash
   git tag v0.6.0
   git push origin v0.6.0
   ```
3. Watch *Actions → Release*: it checks the version, then builds and smoke-tests the image, publishes it for Intel/AMD and ARM to Docker Hub and ghcr.io (with an SBOM and build provenance), starts the published ARM image once as a check, and publishes the package (about 15 minutes; the ARM build runs under emulation).
4. Test it like a customer, from an empty folder with no repository (next section).

## Testing a release like a customer
**pip:**
```bash
python -m venv lumida-test
lumida-test\Scripts\activate          # macOS/Linux: source lumida-test/bin/activate
pip install lumida
lumida setup
lumida serve
```
Then open http://127.0.0.1:8000.

**Docker:** check both architectures are there, then run it from an empty folder:
```bash
docker buildx imagetools inspect rohanch07/lumida:0.6.0    # lists linux/amd64 and linux/arm64
curl -fsSLO https://raw.githubusercontent.com/RohanCh07/Lumida/main/deploy/docker-compose.yml
curl -fsSL https://raw.githubusercontent.com/RohanCh07/Lumida/main/deploy/.env.example -o .env
# set POSTGRES_PASSWORD in .env
docker compose up -d
docker compose logs lumida | grep "Setup code"
```
Then open http://127.0.0.1:8000 and create the first admin with that code.

**No internet at the customer (air-gapped):**
```bash
docker pull rohanch07/lumida:0.6.0
docker save rohanch07/lumida:0.6.0 -o lumida-0.6.0.tar
```
They copy the file over and run `docker load -i lumida-0.6.0.tar`, then `docker compose up -d`.
