// NE2000 register subset used by ELKS ne0. The XT transfers DMA bytes on
// the 8-bit ISA bus. Each WebSocket carries Ethernet frames for one tab.
(() => {
    const enabled = !!document.querySelector('meta[name="marty-ne2000"][content="enabled"]');
    window.martyNicEnabled = () => enabled;
    if (!enabled) return;

    let socket, pending = [], retried = false;
    const warning = document.createElement("div");
    warning.id = "net_status";
    warning.setAttribute("role", "status");
    warning.textContent = "Guest network disconnected. Retry inside the guest after reconnecting.";
    warning.hidden = true;
    document.body.append(warning);
    function connect() {
        if (socket && socket.readyState < 2) return;
        socket = new WebSocket("wss://" + location.host + "/net");
        socket.binaryType = "arraybuffer";
        socket.onopen = () => {
            warning.hidden = true;
            retried = false;
            for (const frame of pending) socket.send(frame);
            pending = [];
        };
        socket.onmessage = event => receive(new Uint8Array(event.data));
        socket.onclose = () => {
            warning.hidden = false;
            if (!retried) {
                retried = true;
                setTimeout(connect, 2000);
            }
        };
    }
    function transmit(frame) {
        if (socket?.readyState === WebSocket.OPEN) {
            if (socket.bufferedAmount < 65536) socket.send(frame);
        } else {
            if (pending.length < 16) pending.push(frame);
            connect();
        }
    }

    const ram = new Uint8Array(65536);
    const page0 = new Uint8Array(16), page1 = new Uint8Array(16);
    const mac = [0x52,0x54,0x00,0x12,0x34,0x56];
    let cr, isr, tsr, line, edge, addr, count;
    function reset() {
        page0.fill(0);
        page1.fill(0);
        page1.set(mac, 1);
        ram.fill(0,0,32);
        // ELKS probes a 16-bit card's station PROM at even addresses.
        mac.forEach((b,i) => { ram[i*2] = b; });
        ram[28] = ram[30] = 0x57;
        cr = 0x21;
        isr = 0x80;
        tsr = addr = count = 0;
        edge = line = false;
    }
    reset();
    function interrupt() {
        const level = !!(isr & page0[15] & 0x7f);
        if (level && !line) edge = true;
        line = level;
    }
    function advance() {
        addr = (addr+1) & 65535;
        if (page0[2] && addr === page0[2]*256) addr = page0[1]*256;
        if (count && !--count) {
            isr |= 0x40;
            interrupt();
        }
    }
    function receive(frame) {
        if (!(cr & 2) || cr & 1 || page0[12] & 0x20 || frame.length < 14 || frame.length > 1514) return;
        const broadcast = frame.subarray(0,6).every(x=>x===255);
        if (!(page0[12] & 16) && !(broadcast && page0[12] & 4) &&
            !frame.subarray(0,6).every((x,i)=>x===page1[i+1])) return;
        const first = page0[1], stop = page0[2], current = page1[7], boundary = page0[3];
        if (current < first || current >= stop || boundary < first || boundary >= stop) return;
        const size = Math.max(60,frame.length)+4;
        const pages = Math.ceil((size+4)/256);
        const free = boundary > current ? boundary-current : stop-current+boundary-first;
        if (pages >= free) return;
        const next = first + (current-first+pages) % (stop-first);
        let pos = current*256;
        ram.set([broadcast ? 0x21 : 1, next, size & 255, size >> 8],pos);
        pos += 4;
        for (let i=0;i<size;i++) {
            ram[pos++] = frame[i] || 0;
            if (pos === stop*256) pos = first*256;
        }
        page1[7] = next;
        isr |= 1;
        interrupt();
    }
    window.martyNicIrq = () => {
        const result = edge;
        edge = false;
        return result;
    };
    window.martyNicRead = reg => {
        if (reg === 31) { reset(); return 0; }
        if (reg === 0) return cr;
        if (reg === 16 || reg === 17) {
            const b = ram[addr];
            advance();
            return b;
        }
        if (reg > 15) return 255;
        if ((cr >> 6) === 1) return page1[reg];
        if ((cr >> 6) === 2) return page0[reg];
        switch(reg) {
            case 3: return page0[3];
            case 4: return tsr;
            case 7: return isr;
            case 8: return addr & 255;
            case 9: return addr >> 8;
            case 12: return 1;
            default: return 0;
        }
    };
    window.martyNicWrite = (reg,value) => {
        if (reg === 31) { isr |= 0x80; return; }
        if (reg === 16 || reg === 17) {
            if (addr >= 0x4000 && addr < 0x8000) ram[addr] = value;
            advance();
            return;
        }
        if (reg > 15) return;
        if (reg === 0) {
            cr = value & ~4;
            if (value & 2) isr &= ~0x80;
            if (value & 4) {
                const start = page0[4]*256, len = page0[5] | page0[6]<<8;
                if (len >= 14 && len <= 1514 && start+len <= ram.length) {
                    transmit(ram.slice(start,start+len));
                    tsr = 1;
                    isr |= 2;
                } else {
                    tsr = 8;
                    isr |= 8;
                }
            }
        } else if ((cr >> 6) === 1) {
            page1[reg] = value;
        } else if (reg === 7) {
            isr &= ~value;
        } else {
            page0[reg] = value;
            if (reg === 8 || reg === 9) addr = page0[8] | page0[9]<<8;
            if (reg === 10 || reg === 11) count = page0[10] | page0[11]<<8;
        }
        interrupt();
    };
})();
