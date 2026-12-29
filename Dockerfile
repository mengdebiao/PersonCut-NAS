ARG PYTHON_IMAGE=python:3.14.11-slim-trixie
FROM ${PYTHON_IMAGE} AS ffmpeg-build
RUN sed -i 's|http://deb.debian.org|https://deb.debian.org|g' /etc/apt/sources.list.d/debian.sources \
    && apt-get -o Acquire::Retries=3 update && apt-get -o Acquire::Retries=3 install -y --no-install-recommends gcc libc6-dev make pkg-config nasm libx264-dev xz-utils \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /build
COPY vendor/ffmpeg-9.1.tar.xz ./
RUN echo '1a4d394ae63d190a526cd052eb4415c156b5c5e2df37efab41a7de0b8fde2433  ffmpeg-9.1.tar.xz' | sha256sum -c - \
    && tar -xf ffmpeg-9.1.tar.xz \
    && cd ffmpeg-9.1 \
    && ./configure --prefix=/opt/ffmpeg --disable-doc --disable-debug --disable-ffplay --disable-autodetect \
       --disable-everything --enable-gpl --enable-libx264 --enable-pthreads --disable-network \
       --enable-decoder=h264,hevc,aac,opus,pcm_s16le,pcm_s24le,mpeg4,mpeg2video,mjpeg,vp8,vp9,av1,mp3,ac3,wrapped_avframe \
       --enable-parser=h264,hevc,aac,opus,mpeg4video,mpegvideo,vp8,vp9,av1,mpegaudio,ac3 \
       --enable-demuxer=mov,matroska,avi,mpegts,mpegvideo,mpegps,concat,image2 \
       --enable-indev=lavfi --enable-encoder=libx264,aac,mjpeg,rawvideo,pcm_f32le \
       --enable-filter=fps,scale,pad,format,split,hstack,aresample,aformat,anull,null,trim,atrim,setpts,asetpts,color,testsrc2,sine \
       --enable-muxer=mp4,mov,image2,rawvideo,pcm_f32le --enable-protocol=file,pipe \
       --enable-bsf=extract_extradata,h264_mp4toannexb,hevc_mp4toannexb,aac_adtstoasc \
    && make -j2 > /build/compile.log 2>&1 \
    && make install > /build/install.log 2>&1

FROM ffmpeg-build AS sqlite-build
COPY vendor/sqlite-autoconf-3550000.tar.gz ./
RUN echo '1d9c4569215c99f8e8e1c4a8aa405a89105de45bb1ce010a6bfba9dfa74049e8  sqlite-autoconf-3550000.tar.gz' | sha256sum -c - \
    && tar -xf sqlite-autoconf-3550000.tar.gz \
    && cd sqlite-autoconf-3550000 \
    && ./configure --prefix=/opt/sqlite --disable-static --disable-readline --enable-threadsafe --soname=legacy \
    && make -j2 > /build/sqlite-compile.log 2>&1 \
    && make install > /build/sqlite-install.log 2>&1 \
    && strip --strip-debug /opt/sqlite/lib/libsqlite3.so.3.55.0

FROM ${PYTHON_IMAGE} AS python-dependencies
ENV PYTHONDONTWRITEBYTECODE=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /build
COPY requirements.txt ./
COPY scripts/compact_python.py ./
RUN pip install --no-cache-dir -r requirements.txt \
    && python compact_python.py /opt/personcut-python

FROM ${PYTHON_IMAGE} AS runtime
LABEL org.opencontainers.image.version="0.0.6"
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_DISABLE_PIP_VERSION_CHECK=1 \
    OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 ORT_THREADS=1 \
    TZ=Asia/Shanghai DATA_DIR=/data MODEL_DIR=/opt/personcut/models STORAGE_ROOT=/storage \
    LD_LIBRARY_PATH=/opt/personcut/sqlite
RUN sed -i 's|http://deb.debian.org|https://deb.debian.org|g' /etc/apt/sources.list.d/debian.sources \
    && apt-get -o Acquire::Retries=3 update && apt-get -o Acquire::Retries=3 install -y --no-install-recommends libstdc++6 libgomp1 libx264-164 tini tzdata \
    && rm -rf /var/lib/apt/lists/*
COPY --from=ffmpeg-build /opt/ffmpeg/bin/ffmpeg /opt/ffmpeg/bin/ffprobe /usr/local/bin/
COPY --from=ffmpeg-build /build/ffmpeg-9.1/COPYING.GPLv2 /opt/personcut/licenses/FFmpeg-GPL-2.0.txt
COPY --from=ffmpeg-build /build/ffmpeg-9.1.tar.xz /opt/personcut/licenses/sources/ffmpeg-9.1.tar.xz
COPY --from=sqlite-build /opt/sqlite/lib/libsqlite3.so.3.55.0 /opt/personcut/sqlite/libsqlite3.so.0
RUN python -c "import sqlite3; assert sqlite3.sqlite_version == '3.55.0', sqlite3.sqlite_version; assert sqlite3.threadsafety == 3, sqlite3.threadsafety"
WORKDIR /opt/personcut
COPY requirements.txt ./
COPY --from=python-dependencies /opt/personcut-python/ /usr/local/lib/python3.14/site-packages/
COPY --from=python-dependencies /usr/local/bin/uvicorn /usr/local/bin/
RUN useradd --uid 10001 --create-home personcut
COPY personcut ./personcut
COPY models ./models
COPY THIRD_PARTY_NOTICES.md ./
COPY LICENSE ./
COPY licenses ./licenses
RUN mkdir -p /data /storage && chown 10001:10001 /data
USER 10001:10001
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health',timeout=4)"
ENTRYPOINT ["/usr/bin/tini","--"]
CMD ["python","-m","personcut"]

FROM runtime AS test
USER root
COPY requirements-dev.txt ./
RUN pip install --no-cache-dir -r requirements-dev.txt
COPY pyproject.toml ./
COPY tests ./tests
CMD ["python","-m","pytest","tests","-q"]

FROM runtime AS production
