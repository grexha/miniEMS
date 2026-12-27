ARG BUILD_FROM
FROM ${BUILD_FROM}

# Python dependencies. The compilers are only needed while pip builds wheels
# that have no musl binary – they are removed again in the same layer.
COPY requirements.txt /tmp/requirements.txt
RUN apk add --no-cache --virtual .build-deps gcc musl-dev libffi-dev \
    && pip install --no-cache-dir -r /tmp/requirements.txt \
    && apk del .build-deps \
    && rm /tmp/requirements.txt

# Copy application source
COPY rootfs/usr/bin/ /usr/bin/

ENTRYPOINT ["python3", "/usr/bin/main.py"]
