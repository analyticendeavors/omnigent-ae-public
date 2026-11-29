# The egress proxy image for a user's OmniGent host container (2026-10-20):
# Canonical's Squid image with squid.conf baked in, so nothing on the box is
# bind-mounted into the container. Built by deploy/host-container.sh build,
# with deploy/host-container/ as the build context.
# The tag and digest are pinned together; to move them, pick a newer
# ubuntu/squid tag on Docker Hub, `docker pull` it, and copy both from
# `docker image inspect --format '{{index .RepoDigests 0}}'`.
FROM ubuntu/squid:6.6-24.04_edge@sha256:d9c34c5ab74c6dd41cf1070d9b4221aac072e67e983527ca2d41512958f77506

COPY squid.conf /etc/squid/squid.conf
RUN /usr/sbin/squid -k parse -f /etc/squid/squid.conf
