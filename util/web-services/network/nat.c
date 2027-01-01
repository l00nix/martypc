// A private, IPv4-only libslirp instance per tab. 16-bit network order
// lengths delimit Ethernet frames on stdin/stdout. No tap or host forwards.
#include <slirp/libslirp.h>
#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>
#include <time.h>
#include <poll.h>
#include <errno.h>
#include <limits.h>

static struct pollfd fds[128];
static int count;
static int64_t now(void *ctx) {
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return t.tv_sec * 1000000000LL + t.tv_nsec;
}
static void noop(void *ctx) {}
static void nop_fd(int fd, void *ctx) {}
static void guest_error(const char *msg, void *ctx) {}
static int add_fd(int fd, int want, void *ctx) {
    if (count >= 128) exit(2);
    fds[count] = (struct pollfd){fd,
        ((want & SLIRP_POLL_IN) ? POLLIN : 0) |
        ((want & SLIRP_POLL_OUT) ? POLLOUT : 0) |
        ((want & SLIRP_POLL_PRI) ? POLLPRI : 0), 0};
    return count++;
}
static int ready(int idx, void *ctx) {
    int ev = fds[idx].revents;
    return ((ev & POLLIN) ? SLIRP_POLL_IN : 0) |
           ((ev & POLLOUT) ? SLIRP_POLL_OUT : 0) |
           ((ev & POLLPRI) ? SLIRP_POLL_PRI : 0) |
           ((ev & POLLERR) ? SLIRP_POLL_ERR : 0) |
           ((ev & POLLHUP) ? SLIRP_POLL_HUP : 0);
}
static ssize_t send_frame(const void *buf, size_t n, void *ctx) {
    if (n > 1518) return -1;
    uint16_t length = htons(n);
    if (fwrite(&length,2,1,stdout)!=1 || fwrite(buf,1,n,stdout)!=n || fflush(stdout)) exit(0);
    return n;
}
int main(void) {
    SlirpConfig cfg = {.version=4, .in_enabled=true, .disable_host_loopback=true,
                       .disable_dhcp=true, .if_mtu=1500, .if_mru=1500};
    inet_pton(AF_INET,"10.0.2.0",&cfg.vnetwork);
    inet_pton(AF_INET,"255.255.255.0",&cfg.vnetmask);
    inet_pton(AF_INET,"10.0.2.2",&cfg.vhost);
    inet_pton(AF_INET,"10.0.2.3",&cfg.vnameserver);
    inet_pton(AF_INET,"10.0.2.15",&cfg.vdhcp_start);
    SlirpCb cb = {.send_packet=send_frame, .guest_error=guest_error, .clock_get_ns=now,
                  .register_poll_fd=nop_fd, .unregister_poll_fd=nop_fd, .notify=noop};
    Slirp *net = slirp_new(&cfg,&cb,NULL);
    if (!net) return 1;
    setvbuf(stdin,NULL,_IONBF,0);
    for (;;) {
        uint32_t ms = 1000;
        count=1;
        fds[0]=(struct pollfd){0,POLLIN,0};
        slirp_pollfds_fill(net,&ms,add_fd,NULL);
        int r=poll(fds,count,ms);
        if (r<0 && errno==EINTR) continue;
        if (r<0) break;
        slirp_pollfds_poll(net,0,ready,NULL);
        if (fds[0].revents) {
            uint8_t frame[1518];
            uint16_t n;
            if (fread(&n,2,1,stdin)!=1) break;
            n=ntohs(n);
            if (n<14 || n>sizeof(frame) || fread(frame,1,n,stdin)!=n) break;
            slirp_input(net,frame,n);
        }
    }
    slirp_cleanup(net);
    return 0;
}
