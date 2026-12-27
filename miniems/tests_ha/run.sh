#!/bin/sh
# Tests for the HA custom integration, run against a real Home Assistant core.
# They need pytest-homeassistant-custom-component and home-assistant-frontend,
# so they are kept apart from the add-on tests in ../tests. From miniems/:
#
#   docker run --rm -v "$PWD":/w -w /w python:3.13 sh -c \
#     "pip install -q pytest-homeassistant-custom-component home-assistant-frontend && sh tests_ha/run.sh"
#
# The harness only loads custom components from its own testing_config, so the
# integration is copied there first.
set -e
HERE=$(cd "$(dirname "$0")" && pwd)
T=$(python -c "import pathlib, pytest_homeassistant_custom_component as p; print(pathlib.Path(p.__file__).parent / 'testing_config' / 'custom_components')")
rm -rf "$T/miniems"
cp -r "$HERE/../rootfs/usr/bin/integration" "$T/miniems"
rm -rf "$T/miniems/__pycache__"
cd "$HERE" && python -m pytest -q -p no:cacheprovider . "$@"
