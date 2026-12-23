# syntax=docker/dockerfile:1.7

ARG TARGETPLATFORM=linux/arm64
FROM --platform=${TARGETPLATFORM} docker.io/library/ubuntu:24.04@sha256:33ceb71981b602c1a7443a53469e4dba065f7503eab3078a2d7a57a2ab987517 AS builder

ARG NGINX_VERSION=1.28.0
ARG NGINX_SHA256=c6b5c6b086c0df9d3ca3ff5e084c1d0ef909e6038279c71c1c3e985f576ff76a

ENV DEBIAN_FRONTEND=noninteractive

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        ca-certificates \
        clang \
        curl \
        libpcre2-dev \
        libssl-dev \
        libxml2-dev \
        libxslt1-dev \
        make \
        zlib1g-dev \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /build

RUN curl -fsSLO https://nginx.org/download/nginx-${NGINX_VERSION}.tar.gz \
    && echo "${NGINX_SHA256}  nginx-${NGINX_VERSION}.tar.gz" | sha256sum -c - \
    && tar -xzf nginx-${NGINX_VERSION}.tar.gz \
    && mv nginx-${NGINX_VERSION} src

WORKDIR /build/src

# Keep debug info and preserve relocation records.
RUN export CC=clang \
    && ./configure \
        --prefix=/opt/nginx \
        --sbin-path=sbin/nginx \
        --conf-path=conf/nginx.conf \
        --pid-path=run/nginx.pid \
        --lock-path=run/nginx.lock \
        --http-log-path=logs/access.log \
        --error-log-path=logs/error.log \
        --http-client-body-temp-path=/tmp/nginx_client_body \
        --http-proxy-temp-path=/tmp/nginx_proxy \
        --http-fastcgi-temp-path=/tmp/nginx_fastcgi \
        --http-uwsgi-temp-path=/tmp/nginx_uwsgi \
        --http-scgi-temp-path=/tmp/nginx_scgi \
        --with-cc=clang \
        --with-cc-opt='-g' \
        --with-ld-opt='-Wl,--emit-relocs' \
        --with-http_ssl_module \
        --with-http_v2_module \
        --with-http_realip_module \
        --with-http_addition_module \
        --with-http_xslt_module \
        --with-http_sub_module \
        --with-http_dav_module \
        --with-http_flv_module \
        --with-http_mp4_module \
        --with-http_gunzip_module \
        --with-http_gzip_static_module \
        --with-http_auth_request_module \
        --with-http_random_index_module \
        --with-http_secure_link_module \
        --with-http_stub_status_module \
        --with-threads \
        --with-pcre-jit \
        --with-stream \
        --with-stream_realip_module \
        --with-stream_ssl_module \
        --with-stream_ssl_preread_module \
        --with-file-aio \
    && make -j"$(nproc)" \
    && make install \
    && mkdir -p /opt/nginx/run

RUN <<'SH'
set -eu
doc_dir=/opt/nginx/share/doc/nginx
install -Dm644 LICENSE "$doc_dir/LICENSE"
{
    printf '%s\n\n' 'This product contains software provided by Nginx, Inc. and its contributors.'
    cat LICENSE
} > "$doc_dir/THIRD_PARTY_NOTICES.txt"
SH

FROM scratch AS artifact
COPY --from=builder /opt/nginx/ /
