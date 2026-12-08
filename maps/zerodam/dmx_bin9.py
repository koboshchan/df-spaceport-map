"""Fast pure-Python Source 2 DMX binary v9 (format vmap 40) writer.

Bypasses Valve's O(N^2) KeyValues2 text DMX parser in resourcecompiler.exe,
allowing 100k+ prop_static .vmap files to load in <1 second instead of 20+ minutes!
"""
import struct
from pathlib import Path
from srctools.dmx import Element, StubElement, ValueType

TYPE_MAP = {
    ValueType.ELEMENT: 1,
    ValueType.INTEGER: 2,
    ValueType.FLOAT: 3,
    ValueType.BOOL: 4,
    ValueType.STRING: 5,
    ValueType.BINARY: 6,
    ValueType.TIME: 7,
    ValueType.COLOR: 8,
    ValueType.VEC2: 9,
    ValueType.VEC3: 10,
    ValueType.VEC4: 11,
    ValueType.ANGLE: 12,
    ValueType.QUATERNION: 13,
    ValueType.MATRIX: 14,
}
UINT64_TYPE = 15


def export_vmap_bin9(root: Element, out_path: Path, fmt_name: str = "vmap", fmt_ver: int = 40) -> None:
    """Write a srctools DMX Element tree directly as Source 2 binary v9 DMX.

    Strings prefixed with '__U64__' (e.g. '__U64__0x1234abcd') are encoded as native
    DMX binary v9 uint64 (type 15, little-endian uint64).
    """
    elements: list[Element] = [root]
    elem_to_ind: dict = {root.uuid: 0}
    used_strings: set[str] = {"name"}

    # Pass 1: BFS collect all elements & string table entries
    for elem in elements:
        used_strings.add(elem.type)
        used_strings.add(elem.name)
        for attr in elem.values():
            if attr.name == "name":
                continue
            used_strings.add(attr.name)
            at = attr.type
            if at is ValueType.ELEMENT:
                for sub in attr.iter_elem():
                    if not isinstance(sub, StubElement) and sub.uuid not in elem_to_ind:
                        elem_to_ind[sub.uuid] = len(elements)
                        elements.append(sub)
            elif at is ValueType.STRING and not attr.is_array:
                s = attr.val_str
                if not s.startswith("__U64__"):
                    used_strings.add(s)

    string_list = sorted(used_strings)
    str_to_ind = {s: i for i, s in enumerate(string_list)}

    chunks: list[bytes] = []
    append = chunks.append
    pack = struct.pack

    # Header + 0 prefix elements
    append(f"<!-- dmx encoding binary 9 format {fmt_name} {fmt_ver} -->\n\x00".encode("ascii"))
    append(pack("<i", 0))  # 0 prefix elements

    # String table
    append(pack("<i", len(string_list)))
    append(b"\x00".join(s.encode("utf-8") for s in string_list) + b"\x00")

    # Element directory
    append(pack("<i", len(elements)))
    for elem in elements:
        append(pack("<ii", str_to_ind[elem.type], str_to_ind[elem.name]))
        append(elem.uuid.bytes_le)

    # Element attribute payloads
    for elem in elements:
        attrs = [a for a in elem.values() if a.name != "name"]
        append(pack("<i", len(attrs)))
        for attr in attrs:
            aname_i = str_to_ind[attr.name]
            at = attr.type

            # Special-case scalar __U64__ -> native DMX v9 uint64 (type 15)
            if at is ValueType.STRING and not attr.is_array:
                sv = attr.val_str
                if sv.startswith("__U64__"):
                    raw_s = sv[7:]
                    u64 = int(raw_s, 16) if raw_s.startswith(("0x", "0X")) else int(raw_s)
                    append(pack("<iBQ", aname_i, UINT64_TYPE, u64 & 0xFFFFFFFFFFFFFFFF))
                    continue
                append(pack("<iBi", aname_i, 5, str_to_ind[sv]))
                continue

            base_t = TYPE_MAP[at]
            if not attr.is_array:
                append(pack("<iB", aname_i, base_t))
                if at is ValueType.ELEMENT:
                    sub = attr.val_elem
                    if sub is None:
                        append(pack("<i", -1))
                    elif isinstance(sub, StubElement):
                        if sub.uuid is None:
                            append(pack("<i", -1))
                        else:
                            append(pack("<i", -2))
                            append(str(sub.uuid).encode("ascii") + b"\x00")
                    else:
                        append(pack("<i", elem_to_ind[sub.uuid]))
                elif at is ValueType.INTEGER:
                    append(pack("<i", attr.val_int))
                elif at is ValueType.FLOAT:
                    append(pack("<f", attr.val_float))
                elif at is ValueType.BOOL:
                    append(pack("<B", 1 if attr.val_bool else 0))
                elif at is ValueType.BINARY:
                    bv = attr.val_bytes
                    append(pack("<i", len(bv)))
                    append(bv)
                elif at is ValueType.TIME:
                    append(pack("<i", int(round(attr.val_time * 10000))))
                elif at is ValueType.COLOR:
                    c = attr.val_color
                    append(pack("<4B", c.r, c.g, c.b, c.a))
                elif at is ValueType.VEC2:
                    v = attr.val_vec2
                    append(pack("<2f", v.x, v.y))
                elif at is ValueType.VEC3:
                    v = attr.val_vec3
                    append(pack("<3f", v.x, v.y, v.z))
                elif at is ValueType.VEC4:
                    v = attr.val_vec4
                    append(pack("<4f", v.x, v.y, v.z, v.w))
                elif at is ValueType.ANGLE:
                    a = attr.val_ang
                    append(pack("<3f", a.pitch, a.yaw, a.roll))
                elif at is ValueType.QUATERNION:
                    q = attr.val_quat
                    append(pack("<4f", q.x, q.y, q.z, q.w))
                elif at is ValueType.MATRIX:
                    m = attr.val_mat
                    append(pack("<16f", *(m[r, c] for r in range(4) for c in range(4))))
            else:
                append(pack("<iB", aname_i, base_t + 32))
                if at is ValueType.ELEMENT:
                    items = list(attr.iter_elem())
                    append(pack("<i", len(items)))
                    for sub in items:
                        if sub is None:
                            append(pack("<i", -1))
                        elif isinstance(sub, StubElement):
                            if sub.uuid is None:
                                append(pack("<i", -1))
                            else:
                                append(pack("<i", -2))
                                append(str(sub.uuid).encode("ascii") + b"\x00")
                        else:
                            append(pack("<i", elem_to_ind[sub.uuid]))
                elif at is ValueType.INTEGER:
                    items = list(attr.iter_int())
                    append(pack(f"<i{len(items)}i", len(items), *items))
                elif at is ValueType.FLOAT:
                    items = list(attr.iter_float())
                    append(pack(f"<i{len(items)}f", len(items), *items))
                elif at is ValueType.BOOL:
                    items = [1 if x else 0 for x in attr.iter_bool()]
                    append(pack(f"<i{len(items)}B", len(items), *items))
                elif at is ValueType.STRING:
                    items = list(attr.iter_str())
                    append(pack("<i", len(items)))
                    if items:
                        append(b"\x00".join(s.encode("utf-8") for s in items) + b"\x00")
                elif at is ValueType.BINARY:
                    items = list(attr.iter_bytes())
                    append(pack("<i", len(items)))
                    for bv in items:
                        append(pack("<i", len(bv)))
                        append(bv)
                elif at is ValueType.COLOR:
                    items = list(attr.iter_color())
                    append(pack("<i", len(items)))
                    for c in items:
                        append(pack("<4B", c.r, c.g, c.b, c.a))
                elif at is ValueType.VEC2:
                    items = list(attr.iter_vec2())
                    append(pack("<i", len(items)))
                    for v in items:
                        append(pack("<2f", v.x, v.y))
                elif at is ValueType.VEC3:
                    items = list(attr.iter_vec3())
                    append(pack("<i", len(items)))
                    for v in items:
                        append(pack("<3f", v.x, v.y, v.z))
                elif at is ValueType.VEC4:
                    items = list(attr.iter_vec4())
                    append(pack("<i", len(items)))
                    for v in items:
                        append(pack("<4f", v.x, v.y, v.z, v.w))
                elif at is ValueType.ANGLE:
                    items = list(attr.iter_ang())
                    append(pack("<i", len(items)))
                    for a in items:
                        append(pack("<3f", a.pitch, a.yaw, a.roll))
                elif at is ValueType.QUATERNION:
                    items = list(attr.iter_quat())
                    append(pack("<i", len(items)))
                    for q in items:
                        append(pack("<4f", q.x, q.y, q.z, q.w))
                elif at is ValueType.MATRIX:
                    items = list(attr.iter_mat())
                    append(pack("<i", len(items)))
                    for m in items:
                        append(pack("<16f", *(m[r, c] for r in range(4) for c in range(4))))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(b"".join(chunks))
