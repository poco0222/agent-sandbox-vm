#!/bin/sh
set -eu
tests=$(CDPATH='' cd -- "$(dirname "$0")" && pwd)
python3 -B -I "$tests/test_dependencies.py"
python3 -B -I "$tests/test_network_setup.py"
python3 -B -I "$tests/test_install.py"
