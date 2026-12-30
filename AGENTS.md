# Working here

- `README.md` says what the package does and how to release it. `./check.sh` runs every check.
- A change is a pull request to `main`. It reaches the services only with a release, and every service takes the newest release at its next build, so a release must not break a caller.
- This repository is public. Nothing private goes into it: no names of hosts, accounts or people, and no working notes. The maintainer keeps those in the private repository `Xopher00/infrastructure`: the rules in `APPROACH.md`, this package's state in `notes/python-kit/`.
