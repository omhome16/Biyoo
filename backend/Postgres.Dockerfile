FROM postgres:16-alpine AS build

ARG PGVECTOR_VERSION=0.8.2
RUN apk add --no-cache build-base curl \
    && mkdir /pgvector \
    && curl --fail --silent --show-error --location --retry 3 \
       "https://codeload.github.com/pgvector/pgvector/tar.gz/refs/tags/v${PGVECTOR_VERSION}" \
       --output /tmp/pgvector.tar.gz \
    && tar -xzf /tmp/pgvector.tar.gz -C /pgvector --strip-components=1 \
    && make -C /pgvector -j2 OPTFLAGS="" with_llvm=no \
    && make -C /pgvector install with_llvm=no DESTDIR=/install

FROM postgres:16-alpine
COPY --from=build /install/usr/local/ /usr/local/
