"use strict";
(() => {
    const byId = id => document.getElementById(id);
    const picker = byId("vhd_input");
    const choose = byId("vhd_choose");
    const clear = byId("vhd_clear");
    const message = byId("vhd_status");
    const title = byId("vhd_name");
    let data, filename, error = "", busy = false, dirty = false;

    // A static deployment can omit both the library and its backend.
    const enabled = !!document.querySelector('meta[name="marty-vhd-library"][content="enabled"]');
    window.martyLibraryEnabled = () => enabled;
    const library = byId("library");
    library.hidden = byId("library_label").hidden = !enabled;
    const disks = new Map();
    const initial = enabled ? location.hash.slice(1) : "";
    let queued = "";
    let revision = 0, waiting = enabled;
    const saved = new Map();
    const group = byId("saved_disks");
    let selectedVersion = null;
    function showSaved() {
        const entries = [...saved].sort((a,b) => a[1].localeCompare(b[1]));
        group.replaceChildren(...entries.map(([key, label]) => new Option(label, key)));
        group.hidden = !saved.size;
    }
    async function listSaved() {
        try {
            const response = await fetch("/api/disks", {cache: "no-store", signal: AbortSignal.timeout(10000)});
            if (!response.ok) throw Error();
            const catalog = await response.json();
            const templates = byId("template_disks");
            for (const [id, name] of Object.entries(catalog.templates)) {
                disks.set(id, name);
                templates.append(new Option(name, id));
            }
            templates.hidden = !disks.size;
            for (const [id, name] of Object.entries(catalog.saved)) {
                saved.set("saved-" + id, name);
            }
            showSaved();
            if (saved.has(initial) || disks.has(initial)) queued = initial;
            else if (initial.startsWith("saved-")) error = "Saved disk unavailable. Select another disk.";
        } catch {
            if (initial) error = "Library unavailable. Reload to retry or select another disk.";
            else group.parentElement.after(Object.assign(document.createElement("span"), {textContent:"Saved disks unavailable"}));
        } finally {
            waiting = false;
            render();
        }
    }
    function render() {
        if (!elements) return;
        const compatible = state.systems.length && ["ibm5150_xtide", "ibm5160_xtide"].includes(activeSystem().machineConfig);
        const unsupported = !compatible && !!data;
        choose.disabled = !compatible || waiting || busy || !state.wasmReady;
        library.disabled = choose.disabled;
        const manageable = saved.has(library.value) && !!selectedVersion && !!data && !busy && !state.emulatorLaunchStarted;
        byId("saved_actions").hidden = !manageable;
        message.hidden = manageable && !unsupported;
        library.title = saved.get(library.value) || "";
        clear.hidden = busy || (!data && !error);
        title.hidden = !filename || !!library.value;
        byId("vhd_choose").textContent = busy ? "Loading…" : "Upload VHD";
        title.textContent = busy ? "Reading…" : filename || (compatible ? "Default hard disk" : "No XT-IDE controller");
        title.title = title.textContent;
        message.classList.toggle("problem", !!error || unsupported);
        message.textContent = error || (unsupported ? "Choose the PC 5150 or XT 5160, or remove the disk." :
            data ? (enabled ? "After shutdown, choose Media → Save VHD to Library." :
                "After shutdown, choose Media → Download VHD to keep changes.") :
            compatible && !enabled ? "Choose a fixed VHD to boot a private copy in this tab." :
            compatible ? "Select a library disk or upload a fixed VHD. Each tab runs a private copy." :
            "VHD boot is available on the IBM PC 5150 and XT 5160.");
        if (queued && compatible && state.wasmReady) {
            library.value = queued;
            queued = "";
            loadLibrary();
            return;
        }
        elements.startButton.disabled = !state.wasmReady || !state.systems.length || busy || waiting || !!error || unsupported || state.emulatorLaunchStarted;
    }
    window.renderBootDisk = render;

    function checkFooter(size, footer) {
        const f = new DataView(footer.buffer);
        if (size < 1024 || size % 512 || String.fromCharCode(...footer.subarray(0, 8)) !== "conectix" ||
            f.getUint32(12) !== 0x10000 || f.getUint32(60) !== 2 || f.getBigUint64(16) !== 0xffffffffffffffffn) {
            throw Error("Choose a fixed .vhd file. Raw, dynamic and VHDX disks are unsupported.");
        }
        const checksum = ~footer.reduce((sum, byte, i) => sum + (i >= 64 && i < 68 ? 0 : byte), 0);
        if ((checksum >>> 0) !== f.getUint32(64) || f.getBigUint64(48) !== BigInt(size - 512)) {
            throw Error("The VHD footer checksum or disk size is incorrect.");
        }
        const c = f.getUint16(56), h = f.getUint8(58), s = f.getUint8(59);
        if (!elements.startButton.dataset.xtideFormats.split(" ").includes([c, h, s].join("/"))) {
            throw Error("Unsupported XT-IDE geometry " + [c,h,s].join("/") + ".");
        }
        if (c * h * s * 512 > size - 512 || size > 560 * 1024 * 1024) {
            throw Error("Disk size does not fit the supported XT-IDE geometry.");
        }
    }
    function remember() {
        if (!enabled) return;
        const url = new URL(location.href);
        url.hash = library.value;
        history.replaceState(history.state,"",url);
    }
    async function loadLibrary() {
        const key = library.value;
        selectedVersion = null;
        data = filename = undefined;
        error = "";
        remember();
        if (!disks.has(key) && !saved.has(key)) { render(); return; }
        busy = true;
        render();
        try {
            const response = await fetch(saved.has(key) ? "/api/disks/" + key.slice(6) : "/library/" + key + ".vhd");
            if (!response.ok) throw Error("Disk unavailable. Select the default disk and try again.");
            const raw = new Uint8Array(await response.arrayBuffer());
            checkFooter(raw.length, raw.slice(-512));
            selectedVersion = response.headers.get("X-VHD-Version");
            data = raw;
            filename = (saved.get(key) || key) + ".vhd";
        } catch (err) {
            error = err.message;
        } finally {
            busy = false;
            render();
        }
    }
    library.onchange = loadLibrary;

    const manage = byId("manage_vhd"), renameName = byId("rename_name");
    const apply = byId("manage_submit"), dismiss = byId("manage_cancel");
    const problem = byId("manage_error");
    let target = null, changing = false;

    function editSaved(action) {
        const key = library.value, label = saved.get(key);
        if (!label || !selectedVersion || busy || state.emulatorLaunchStarted) return;
        target = {action, key, label, version: selectedVersion};
        const deleting = action === "delete";
        byId("manage_title").textContent = deleting ? "Delete “" + label + "”?" : "Rename saved VHD";
        byId("manage_detail").textContent = deleting
            ? "This permanently removes the saved disk from the shared library for everyone. This cannot be undone."
            : "Everyone using the library will see the new name. Bookmarks for the old name may stop working.";
        byId("rename_fields").hidden = renameName.disabled = deleting;
        renameName.value = label;
        problem.textContent = "";
        apply.textContent = deleting ? "Delete disk" : "Rename";
        apply.classList.toggle("danger", deleting);
        manage.showModal();
        if (deleting) dismiss.focus();
        else { renameName.focus(); renameName.select(); }
    }
    byId("vhd_rename").onclick = () => editSaved("rename");
    byId("vhd_delete").onclick = () => editSaved("delete");
    manage.oncancel = e => { if (changing) e.preventDefault(); };
    dismiss.onclick = () => manage.close();
    manage.addEventListener("keydown", e => e.stopPropagation());
    byId("manage_form").onsubmit = async e => {
        e.preventDefault();
        if (!manage.open || changing || !target) return;
        const {action, key, label, version} = target;
        const deleting = action === "delete";
        const headers = {"X-VHD-Action": action, "X-VHD-Version": version};
        if (deleting) {
            headers["X-VHD-Confirm"] = label;
        } else {
            const next = renameName.value.trim().replace(/\.vhd$/i, "").trim();
            if (next === label) { manage.close(); return; }
            if (!/^[A-Za-z0-9][A-Za-z0-9 _-]{0,47}$/.test(next)) {
                problem.textContent = "Start with a letter or number. Use only letters, numbers, spaces, underscores and dashes.";
                renameName.focus();
                return;
            }
            headers["X-VHD-Name"] = next;
        }
        changing = apply.disabled = dismiss.disabled = renameName.disabled = true;
        problem.textContent = "";
        try {
            const response = await fetch("/api/disks/" + key.slice(6), {
                method: "POST", headers, signal: AbortSignal.timeout(30000)
            });
            const reply = await response.json().catch(() => null);
            if (!response.ok || !(deleting ? reply?.deleted === key.slice(6) : reply?.version && reply?.id)) {
                throw Error(typeof reply === "string" ? reply : "Reload the launcher to check the library.");
            }
            saved.delete(key);
            if (!deleting) saved.set("saved-" + reply.id, reply.name);
            showSaved();
            library.value = deleting ? "" : "saved-" + reply.id;
            selectedVersion = deleting ? null : reply.version;
            if (deleting) data = filename = undefined;
            else filename = reply.name + ".vhd";
            remember();
            manage.close();
            render();
            library.focus();
        } catch (err) {
            problem.textContent = err.message || "Reload the launcher to check the library.";
        } finally {
            changing = apply.disabled = dismiss.disabled = false;
            renameName.disabled = deleting;
            if (manage.open) {
                if (deleting) dismiss.focus();
                else { renameName.focus(); renameName.select(); }
            }
        }
    };
    choose.onclick = () => picker.click();
    clear.onclick = () => {
        library.value = "";
        remember();
        data = filename = undefined;
        error = "";
        render();
    };
    picker.onchange = async () => {
        const file = picker.files[0];
        if (!file || busy) return;
        picker.value = "";
        library.value = "";
        remember();
        busy = true;
        data = filename = undefined;
        error = "";
        render();
        try {
            checkFooter(file.size, new Uint8Array(await file.slice(-512).arrayBuffer()));
            data = new Uint8Array(await file.arrayBuffer());
            filename = file.name;
        } catch (err) {
            error = err.message || "Could not read this disk.";
        } finally {
            busy = false;
            render();
        }
    };
    window.martyBootBytes = () => data;
    window.martyBootName = () => filename;
    window.martyDiskWrite = (offset, bytes) => {
        data.set(bytes, offset);
        revision++;
        dirty = true;
    };
    window.martyDownloadDisk = () => {
        const a = document.createElement("a");
        a.href = URL.createObjectURL(new Blob([data], {type: "application/octet-stream"}));
        a.download = filename.replace(/\.vhd$/i, "") + "-saved.vhd";
        document.body.append(a);
        a.click();
        a.remove();
        setTimeout(() => URL.revokeObjectURL(a.href), 60000);
        dirty = false;
    };
    const dialog = byId("save_vhd"), name = byId("disk_name");
    const status = byId("save_status"), cancel = byId("save_cancel"), submit = byId("save_submit");
    const saveAs = byId("save_as"), saveTitle = byId("save_title");
    let saving = false, result, overwrite;
    // Keep dialog keystrokes out of the emulated keyboard.
    for (const type of ["keydown","keyup","keypress","paste","copy","cut"]) {
        dialog.addEventListener(type, event => event.stopPropagation());
    }
    dialog.oncancel = e => { if (saving) e.preventDefault(); };
    cancel.onclick = () => dialog.close();
    function showSaveOptions(existing) {
        overwrite = existing;
        result = null;
        saveTitle.textContent = existing ? "Overwrite “" + existing.label + "”?" : "Save VHD to Library";
        byId("save_fields").hidden = false;
        byId("overwrite_hint").hidden = saveAs.hidden = !existing;
        byId("copy_fields").hidden = name.disabled = !!existing;
        name.value = filename.replace(/\.vhd$/i, "").replace(/[^A-Za-z0-9 _-]/g, " ").trim().slice(0,43) + " copy";
        submit.textContent = existing ? "Overwrite" : "Save copy";
        submit.classList.toggle("danger", !!existing);
        cancel.textContent = "Cancel";
        status.textContent = "";
        status.classList.remove("problem");
        if (!dialog.open) dialog.showModal();
        if (existing) cancel.focus();
        else { name.focus(); name.select(); }
    }
    saveAs.onclick = () => showSaveOptions(null);
    window.martySaveToLibrary = () => {
        if (!data || dialog.open) return;
        const label = saved.get(library.value);
        showSaveOptions(label && selectedVersion ? {label, version:selectedVersion} : null);
    };
    byId("save_form").onsubmit = async e => {
        e.preventDefault();
        if (saving || !dialog.open) return;
        if (result) {
            const url = new URL(location.href);
            url.hash = "saved-" + result.id;
            history.replaceState({martyView:"launcher"}, "", url);
            location.reload();
            return;
        }
        const label = overwrite ? overwrite.label : name.value.trim().replace(/\.vhd$/i, "").trim();
        status.classList.remove("problem");
        if (!/^[A-Za-z0-9][A-Za-z0-9 _-]{0,47}$/.test(label)) {
            status.textContent = "Start with a letter or number. Use only letters, numbers, spaces, underscores and dashes.";
            status.classList.add("problem");
            name.focus();
            return;
        }
        const snapshot = revision;
        const confirmation = overwrite ? {
            "X-VHD-Action":"overwrite", "X-VHD-Version":overwrite.version, "X-VHD-Confirm":label
        } : {};
        saving = submit.disabled = cancel.disabled = saveAs.disabled = name.disabled = true;
        try {
            status.textContent = "Compressing disk…";
            const stream = new Blob([data]).stream().pipeThrough(new CompressionStream("gzip"));
            const disk = await new Response(stream).blob();
            const part = 768 * 1024;
            let token = "";
            for (let offset = 0; offset < disk.size; offset += part) {
                status.textContent = "Saving… " + Math.floor(100 * offset / disk.size) + "%";
                const response = await fetch("/api/disks", {
                    method: "POST", body: disk.slice(offset, offset + part), signal: AbortSignal.timeout(120000),
                    headers: {...confirmation, "X-VHD-Name": label, "X-VHD-Size": String(disk.size),
                              "X-VHD-Offset": String(offset), "X-VHD-ID": token}
                });
                const reply = await response.json().catch(() => null);
                const last = offset + part >= disk.size;
                if (!reply?.id || response.status !== (!last ? 202 : overwrite ? 200 : 201) ||
                        (last && overwrite && !reply.version)) {
                    throw Error(typeof reply === "string" ? reply : "Save failed. Check the library before retrying.");
                }
                token = reply.id;
                if (last && overwrite) selectedVersion = reply.version;
            }
            result = {id:token};
            if (snapshot === revision) dirty = false;
            byId("save_fields").hidden = saveAs.hidden = true;
            saveTitle.textContent = "Disk saved";
            submit.classList.remove("danger");
            status.textContent = (overwrite ? "Saved changes to “" + label + "”." : "“" + label + "” is now in Saved disks.") +
                (snapshot === revision ? "" : " The guest wrote more data after this copy was taken.");
            cancel.textContent = "Close";
            submit.textContent = "Open library";
        } catch (err) {
            status.textContent = err.message || "Save failed. Please retry or use Download VHD.";
            status.classList.add("problem");
        } finally {
            saving = submit.disabled = cancel.disabled = saveAs.disabled = false;
            name.disabled = !!result || !!overwrite;
            if (result) submit.focus();
            else if (overwrite) cancel.focus();
            else { name.focus(); name.select(); }
        }
    };
    window.addEventListener("beforeunload", e => {
        if (dirty || saving) {
            e.preventDefault();
            e.returnValue = true;
        }
    });
    render();
    if (enabled) listSaved();
})();
