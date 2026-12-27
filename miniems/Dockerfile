ARG BUILD_FROM
FROM ${BUILD_FROM}

# Locked versions with hashes (requirements.in → requirements.txt). Every
# package has a musl wheel for amd64 and aarch64, so no compiler is needed;
# a missing wheel fails the build instead of compiling silently.
COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir --require-hashes --only-binary :all: -r /tmp/requirements.txt \
    && rm /tmp/requirements.txt

# Copy application source
COPY rootfs/usr/bin/ /usr/bin/
# Bytecode now, not at runtime: the app needs no write access to /usr/bin.
# -l = not into integration/, whose files are copied to Home Assistant.
RUN python3 -m compileall -q -l /usr/bin

ENTRYPOINT ["python3", "/usr/bin/main.py"]
