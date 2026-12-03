# Multi-stage: build libpostal + bake address model data, then slim runtime.

FROM python:3.11-slim AS postal-builder

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    curl \
    wget \
    autoconf \
    automake \
    libtool \
    pkg-config \
    git \
    ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# Build libpostal (C library). Skip make-time data download (flaky/interactive);
# fetch models in a separate step via libpostal_data.
WORKDIR /tmp
RUN git clone --depth 1 https://github.com/openvenues/libpostal.git \
 && cd libpostal \
 && ./bootstrap.sh \
 && mkdir -p /postal-data \
 && ./configure --datadir=/postal-data --disable-data-download \
 && make -j1 \
 && make install \
 && ldconfig

# Bake address models into the image (required for parse/expand; covers US formats)
COPY scripts/download_postal_us.sh /tmp/download_postal_us.sh
RUN chmod +x /tmp/download_postal_us.sh \
 && cp /tmp/libpostal/libpostal_data /usr/local/bin/libpostal_data 2>/dev/null || true \
 && /tmp/download_postal_us.sh /postal-data

RUN pip install --no-cache-dir postal


FROM python:3.11-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
    libgeos-c1v5 \
    libgeos-dev \
    curl \
    ca-certificates \
    && rm -rf /var/lib/apt/lists/*

COPY --from=postal-builder /usr/local/lib/ /usr/local/lib/
COPY --from=postal-builder /usr/local/include/ /usr/local/include/
COPY --from=postal-builder /usr/local/bin/ /usr/local/bin/
COPY --from=postal-builder /postal-data /postal-data
RUN ldconfig

ENV LIBPOSTAL_DATA_DIR=/postal-data

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
 && pip install --no-cache-dir postal

COPY src/ ./src/
COPY config/ ./config/
COPY docs/ ./docs/
COPY scripts/ ./scripts/

ENV PYTHONUNBUFFERED=1
ENV PYTHONPATH=/app/src

RUN python -c "from postal.parser import parse_address; print(parse_address('32 Mt Vernon St, Dorchester, MA'))"

CMD ["python", "src/run_scoring.py", "--help"]
