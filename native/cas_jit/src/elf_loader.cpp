/*
 * SPDX-License-Identifier: GPL-3.0-only
 * Copyright (C) the arcane-server contributors
 */
#include "elf_loader.h"

#include <algorithm>
#include <cstdio>

namespace cas_jit {
namespace {

constexpr u32 PT_LOAD = 1, PT_DYNAMIC = 2;
constexpr u16 ET_DYN = 3, EM_AARCH64 = 183;
constexpr u64 DT_NULL = 0, DT_PLTRELSZ = 2, DT_HASH = 4, DT_STRTAB = 5, DT_SYMTAB = 6, DT_RELA = 7, DT_RELASZ = 8,
              DT_INIT = 12, DT_REL = 17, DT_JMPREL = 23, DT_INIT_ARRAY = 25, DT_INIT_ARRAYSZ = 27, DT_RELRSZ = 35,
              DT_RELR = 36, DT_GNU_HASH = 0x6ffffef5, DT_ANDROID_REL = 0x6000000f, DT_ANDROID_RELA = 0x60000011;
constexpr u32 R_AARCH64_NONE = 0, R_AARCH64_ABS64 = 257, R_AARCH64_GLOB_DAT = 1025, R_AARCH64_JUMP_SLOT = 1026,
              R_AARCH64_RELATIVE = 1027;

template <class T> T at(const std::vector<u8> &d, u64 off) {
    if (off > d.size() || d.size() - off < sizeof(T)) throw ElfError("truncated ELF file");
    T v;
    std::memcpy(&v, d.data() + off, sizeof v);
    return v;
}

std::string hex(u64 v) {
    char b[24];
    std::snprintf(b, sizeof b, "%#llx", static_cast<unsigned long long>(v));
    return b;
}

}  // namespace

LoadedModule load_elf(GuestMemory &mem, u64 base, u64 max_size, const std::vector<u8> &d,
                      const std::function<u64(const std::string &)> &resolve) {
    if (d.size() < 64 || std::memcmp(d.data(), "\x7f" "ELF", 4) != 0) throw ElfError("not an ELF file");
    if (d[4] != 2 || d[5] != 1) throw ElfError("not a 64-bit little-endian ELF file");
    if (at<u16>(d, 18) != EM_AARCH64) throw ElfError("not an AArch64 (arm64) ELF file");
    if (at<u16>(d, 16) != ET_DYN) throw ElfError("not a shared object");
    u64 phoff = at<u64>(d, 32);
    u16 phentsize = at<u16>(d, 54), phnum = at<u16>(d, 56);
    if (phentsize != 56) throw ElfError("unexpected program header size");

    LoadedModule m;
    m.base = base;
    m.phnum = phnum;
    u64 span = 0, dynamic = 0, first_load_off = ~u64{0}, first_load_va = 0;
    bool has_dynamic = false;
    for (u16 i = 0; i < phnum; i++) {
        u64 ph = phoff + u64{i} * 56;
        u32 type = at<u32>(d, ph);
        u64 off = at<u64>(d, ph + 8), va = at<u64>(d, ph + 16), filesz = at<u64>(d, ph + 32),
            memsz = at<u64>(d, ph + 40);
        if (type == PT_LOAD) {
            if (filesz > memsz || off > d.size() || d.size() - off < filesz) throw ElfError("bad PT_LOAD segment");
            if (va > max_size || memsz > max_size - va) throw ElfError("the library does not fit its guest region");
            span = std::max(span, va + memsz);
            if (off < first_load_off) first_load_off = off, first_load_va = va;
        } else if (type == PT_DYNAMIC) {
            dynamic = at<u64>(d, ph + 16);
            has_dynamic = true;
        }
    }
    if (!span) throw ElfError("no loadable segment");
    if (!has_dynamic) throw ElfError("no dynamic section");
    m.size = (span + GuestMemory::kGranule - 1) / GuestMemory::kGranule * GuestMemory::kGranule;
    mem.commit(base, m.size);
    for (u16 i = 0; i < phnum; i++) {
        u64 ph = phoff + u64{i} * 56;
        if (at<u32>(d, ph) != PT_LOAD) continue;
        u64 off = at<u64>(d, ph + 8), va = at<u64>(d, ph + 16), filesz = at<u64>(d, ph + 32);
        mem.write_bytes(base + va, d.data() + off, filesz);
    }
    // the program headers as loaded (the first PT_LOAD maps the file's start in an Android library)
    if (phoff >= first_load_off) m.phdr = base + first_load_va + (phoff - first_load_off);

    auto rd64 = [&](u64 a) {
        try {
            return mem.read<u64>(a);
        } catch (const GuestError &) {
            throw ElfError("dynamic data outside the loaded segments at " + hex(a));
        }
    };
    auto rd32 = [&](u64 a) {
        try {
            return mem.read<u32>(a);
        } catch (const GuestError &) {
            throw ElfError("dynamic data outside the loaded segments at " + hex(a));
        }
    };
    u64 symtab = 0, strtab = 0, rela = 0, relasz = 0, jmprel = 0, pltrelsz = 0, initarr = 0, initarrsz = 0, init = 0,
        hash = 0, gnu_hash = 0, relr = 0, relrsz = 0;
    for (u64 p = base + dynamic;; p += 16) {
        u64 tag = rd64(p), val = rd64(p + 8);
        if (tag == DT_NULL) break;
        switch (tag) {
        case DT_SYMTAB: symtab = val; break;
        case DT_STRTAB: strtab = val; break;
        case DT_RELA: rela = val; break;
        case DT_RELASZ: relasz = val; break;
        case DT_JMPREL: jmprel = val; break;
        case DT_PLTRELSZ: pltrelsz = val; break;
        case DT_INIT_ARRAY: initarr = val; break;
        case DT_INIT_ARRAYSZ: initarrsz = val; break;
        case DT_INIT: init = val; break;
        case DT_HASH: hash = val; break;
        case DT_GNU_HASH: gnu_hash = val; break;
        case DT_RELR: relr = val; break;
        case DT_RELRSZ: relrsz = val; break;
        case DT_REL: throw ElfError("REL relocations are not used on arm64");
        case DT_ANDROID_REL:
        case DT_ANDROID_RELA: throw ElfError("Android packed relocations are not supported");
        default: break;
        }
    }
    if (!symtab || !strtab) throw ElfError("no dynamic symbol table");

    // number of dynamic symbols: DT_HASH's nchain, else the end of DT_GNU_HASH's chains, else the section headers
    u64 nsym = 0;
    if (hash) {
        nsym = rd32(base + hash + 4);
    } else if (gnu_hash) {
        u64 h = base + gnu_hash;
        u32 nbuckets = rd32(h), symoffset = rd32(h + 4), bloom = rd32(h + 8);
        u64 buckets = h + 16 + u64{bloom} * 8, chains = buckets + u64{nbuckets} * 4;
        u32 last = 0;
        for (u32 b = 0; b < nbuckets; b++) last = std::max(last, rd32(buckets + u64{b} * 4));
        if (last < symoffset) {
            nsym = symoffset;
        } else {
            while (!(rd32(chains + u64{last - symoffset} * 4) & 1)) last++;
            nsym = u64{last} + 1;
        }
    } else {
        u64 shoff = at<u64>(d, 40);
        u16 shnum = at<u16>(d, 60);
        for (u16 i = 0; i < shnum; i++)
            if (at<u32>(d, shoff + u64{i} * 64 + 4) == 11 /* SHT_DYNSYM */)
                nsym = at<u64>(d, shoff + u64{i} * 64 + 32) / 24;
    }
    auto sym = [&](u64 i) { return base + symtab + i * 24; };
    auto symname = [&](u64 i) {
        try {
            return mem.cstr(base + strtab + rd32(sym(i)), 1024);
        } catch (const GuestError &) {
            throw ElfError("symbol name outside the loaded segments");
        }
    };
    auto shndx = [&](u64 i) { return static_cast<u16>(rd32(sym(i) + 4) >> 16); };
    for (u64 i = 1; i < nsym; i++)
        if (shndx(i) != 0) m.exports[symname(i)] = base + rd64(sym(i) + 8);

    std::map<u64, u64> resolved;  // symbol index -> address
    auto symbol_value = [&](u64 si) {
        if (si >= nsym) throw ElfError("relocation names symbol " + std::to_string(si) + " of " + std::to_string(nsym));
        if (shndx(si) != 0) return base + rd64(sym(si) + 8);
        auto it = resolved.find(si);
        if (it != resolved.end()) return it->second;
        std::string name = symname(si);
        u64 v = resolve(name);
        m.imports.push_back(name);
        resolved[si] = v;
        return v;
    };
    auto relocate = [&](u64 table, u64 size) {
        for (u64 r = base + table; r < base + table + size; r += 24) {
            u64 off = base + rd64(r), info = rd64(r + 8), addend = rd64(r + 16);
            u32 type = static_cast<u32>(info);
            u64 value;
            switch (type) {
            case R_AARCH64_NONE: continue;
            case R_AARCH64_RELATIVE: value = base + addend; break;
            case R_AARCH64_ABS64: value = symbol_value(info >> 32) + addend; break;
            case R_AARCH64_GLOB_DAT:
            case R_AARCH64_JUMP_SLOT: value = symbol_value(info >> 32); break;
            default: throw ElfError("unsupported relocation type " + std::to_string(type));
            }
            try {
                mem.write<u64>(off, value);
            } catch (const GuestError &) {
                throw ElfError("relocation outside the loaded segments at " + hex(off));
            }
        }
    };
    relocate(rela, relasz);
    relocate(jmprel, pltrelsz);
    // RELR: an address entry relocates one word and sets the next; a bitmap entry covers the 63 words after it
    for (u64 e = 0, where = 0; e < relrsz; e += 8) {
        u64 entry = rd64(base + relr + e);
        auto apply = [&](u64 off) {
            try {
                mem.write<u64>(base + off, base + mem.read<u64>(base + off));
            } catch (const GuestError &) {
                throw ElfError("RELR relocation outside the loaded segments");
            }
        };
        if (!(entry & 1)) {
            apply(entry);
            where = entry + 8;
        } else {
            for (u64 i = 0; (entry >>= 1) != 0; i++)
                if (entry & 1) apply(where + i * 8);
            where += 63 * 8;
        }
    }
    if (init) m.init.push_back(base + init);
    for (u64 i = 0; i < initarrsz / 8; i++) {
        u64 v = rd64(base + initarr + i * 8);
        if (v && v != ~u64{0}) m.init.push_back(v);
    }
    return m;
}

}  // namespace cas_jit
