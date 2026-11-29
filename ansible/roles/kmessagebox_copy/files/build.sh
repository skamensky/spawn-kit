#!/bin/sh
# build.sh DIR VERSION LIBRARY: build KWidgetsAddons from DIR/kf6-kwidgetsaddons_VERSION.orig.tar.xz
# with DIR/kmessagebox-copy.patch, using Ubuntu's own build flags, and put it at LIBRARY in place of
# Ubuntu's copy, which dpkg-divert keeps beside it as LIBRARY.distrib. The diversion names the
# versioned file, so an apt upgrade installs its new release under a new name and the library
# symlink moves to that stock file: the patch then falls away until this role is rerun for it.
set -eu
dir=$1 version=$2 library=$3
rm -rf "$dir/src" "$dir/build"
mkdir "$dir/src"
tar -xJf "$dir/kf6-kwidgetsaddons_$version.orig.tar.xz" -C "$dir/src" --strip-components=1
patch -d "$dir/src" -p0 < "$dir/kmessagebox-copy.patch"
export DEB_BUILD_MAINT_OPTIONS=hardening=+all
CXXFLAGS="$(dpkg-buildflags --get CXXFLAGS) $(dpkg-buildflags --get CPPFLAGS)" \
LDFLAGS="$(dpkg-buildflags --get LDFLAGS)" \
  cmake -S "$dir/src" -B "$dir/build" -G Ninja -DCMAKE_BUILD_TYPE=None -DBUILD_TESTING=OFF \
  -DBUILD_DESIGNERPLUGIN=OFF -DBUILD_PYTHON_BINDINGS=OFF -DBUILD_QCH=OFF -Wno-dev
# One compile job per 1.5 GB available, at most one per CPU (see plasma_taskmanager's build.sh).
jobs=$(awk -v cpus="$(nproc)" '/^MemAvailable:/ { j = int($2 / 1572864); print (j < 1 ? 1 : j > cpus ? cpus : j) }' /proc/meminfo)
ninja -C "$dir/build" -j "$jobs" KF6WidgetsAddons
dpkg-divert --local --rename --divert "$library.distrib" --add "$library"
# Replace by rename, so running programs keep the library they mapped.
install -m 0644 "$dir/build/bin/$(basename "$library")" "$library.spawnkit"
strip --strip-unneeded "$library.spawnkit"
mv -f "$library.spawnkit" "$library"
ldconfig
