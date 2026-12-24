#!/usr/bin/env bash
# Commits what the daily run writes down (posts, numbers, used footage) and pushes it; tries again when somebody pushed meanwhile.
set -e
git config user.name "shorts-bot"
git config user.email "shorts-bot@users.noreply.github.com"
git add content public/bg-parkour/history.json
if git diff --cached --quiet; then echo "nothing new to save"; exit 0; fi
git commit -q -m "$1"
for i in 1 2 3 4; do
  git pull -q --rebase --autostash && git push -q && { echo "saved: $1"; exit 0; }
  sleep $((i * 5))
done
echo "::error::could not push the posts log: the next run might post again"
exit 1
