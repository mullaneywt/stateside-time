#!/bin/sh
# Checks a container image before it can be published, and lists what is in it.
#
#     tools/check-image.sh ARCHIVE [VERSION]
#
# ARCHIVE is what the build wrote (an "OCI archive", holding one image for each kind of
# processor). VERSION, for a release, is the version the image's label must carry.
#
# A published image can't be taken back from people who already have it, so this stops on
# anything unexpected. For each kind of processor it checks that:
#   - the image holds our four files, exactly as they are in the repository, and no others
#   - it starts with the same restrictions as in compose.yaml, and answers with the time
#   - TIME_SOURCE changes the page
# Needs docker, skopeo and, for processors other than this machine's, QEMU.
set -eu

archive=$1
version=${2:-}
expected_files="LICENSE THIRD-PARTY.txt index.html server.py"
port=18080
work=$(mktemp -d)
container=
clean_up() {
  if [ -n "$container" ]; then docker rm -f "$container" > /dev/null; fi
  rm -rf "$work"
}
trap clean_up EXIT

fail() { echo "FAILED: $1" >&2; exit 1; }

cd "$(dirname "$0")/.."   # the repository
[ -f "$archive" ] || fail "no archive at $archive (give its full path)"

for processor in amd64 arm64 arm/v7; do
  echo "== $processor"
  image="stateside-time-check:$(echo "$processor" | tr / -)"
  architecture=${processor%%/*}
  variant=; [ "$processor" = arm/v7 ] && variant="--override-variant v7"
  # $variant is left unquoted on purpose: it is two words, or nothing
  skopeo --override-os linux --override-arch "$architecture" $variant \
    copy --quiet "oci-archive:$archive" "docker-daemon:$image"
  built_for=$(docker image inspect --format '{{.Architecture}}' "$image")
  [ "$built_for" = "$architecture" ] || fail "this image is for $built_for"

  # What is in it. The container is created but not started, so nothing in it can have changed.
  container=$(docker create --platform "linux/$processor" "$image")
  docker cp --quiet "$container:/app" "$work/app"
  docker cp --quiet "$container:/state" "$work/state"
  ls -lA "$work/app"
  found=$(cd "$work/app" && find . -mindepth 1 | sed 's|^\./||' | LC_ALL=C sort | tr '\n' ' ')
  [ "$found" = "$expected_files " ] || fail "/app holds: $found"
  for file in $expected_files; do
    cmp "$file" "$work/app/$file" || fail "$file differs from the repository"
  done
  [ -z "$(ls -A "$work/state")" ] || fail "/state is not empty"
  docker rm "$container" > /dev/null; container=
  rm -rf "$work/app" "$work/state"

  if [ -n "$version" ]; then
    label=$(docker image inspect --format '{{index .Config.Labels "org.opencontainers.image.version"}}' "$image")
    [ "$label" = "$version" ] || fail "its version label is \"$label\", not \"$version\""
    reported=$(docker run --rm --platform "linux/$processor" "$image" --version)
    [ "$reported" = "Stateside Time $version" ] || fail "server.py says it is \"$reported\""
  fi

  # Does it work?
  container=$(docker run -d --platform "linux/$processor" --read-only --cap-drop ALL \
    --security-opt no-new-privileges:true -p "127.0.0.1:$port:8080" -e TIME_SOURCE=local "$image")
  answer=
  for attempt in $(seq 30); do   # an emulated processor starts slowly
    answer=$(curl -fs --noproxy 127.0.0.1 "http://127.0.0.1:$port/api/time") && break
    sleep 1
  done
  echo "$answer"
  case $answer in *'"received"'*) ;; *) docker logs "$container"; fail "it doesn't answer" ;; esac
  curl -fsS --noproxy 127.0.0.1 "http://127.0.0.1:$port/" > "$work/page"
  grep -q '<meta name="time-source" content="local">' "$work/page" || fail "TIME_SOURCE had no effect"
  docker rm -f "$container" > /dev/null; container=
  docker image rm "$image" > /dev/null
done
echo "The image is as expected."
