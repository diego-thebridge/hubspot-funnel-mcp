#!/usr/bin/env bash
# Run before every push. Scans tracked AND untracked files (respecting
# .gitignore) for anything that looks like a credential.
# Uses `git grep` rather than `ls-files | xargs grep`: with nothing to scan,
# BSD xargs (macOS) still runs grep once and the check misfires.
set -uo pipefail
cd "$(git rev-parse --show-toplevel)"
pattern='pat-(na|eu)[0-9]-[0-9a-f-]{20,}|GOCSPX-|AIza[0-9A-Za-z_-]{30,}|-----BEGIN [A-Z ]*PRIVATE KEY|xox[baprs]-|sk-ant-'
if git grep --untracked -nIE "$pattern" -- . ':!scripts/check_secrets.sh'; then
  echo "Possible secret found (see lines above). Not pushing." >&2; exit 1
fi
if git ls-files --cached --others --exclude-standard | grep -E '(^|/)\.env$|config/config\.yaml$'; then
  echo "A local env/config file would be committed. Check .gitignore." >&2; exit 1
fi
echo "No secrets found."
