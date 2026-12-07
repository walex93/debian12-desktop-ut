#!/bin/bash
set -e
DIR="$(cd "$(dirname "$0")" && pwd)"
click build "$DIR" --no-validate
