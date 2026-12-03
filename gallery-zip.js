'use strict';

async function escreverZipStudio(files, readFile, write, progress = () => {}) {
  const limit = 0xffffffff;
  if (!files.length || files.length > 65535) throw new Error('Quantidade de arquivos inválida para ZIP.');
  const table = Uint32Array.from({length: 256}, (_, n) => {
    for (let i = 0; i < 8; i++) n = n & 1 ? 0xedb88320 ^ (n >>> 1) : n >>> 1;
    return n;
  });
  const encoder = new TextEncoder();
  const used = new Set();
  const directory = [];
  let offset = 0;
  let dirSize = 0;

  for (const [index, file] of files.entries()) {
    const base = file.nome.replace(/[\\/:*?"<>|\x00-\x1f]/g, '_').replace(/^\.+/, '').trim() || 'foto';
    const dot = base.lastIndexOf('.');
    let name = base;
    for (let suffix = 2; used.has(name.toLowerCase()); suffix++) {
      name = dot < 0 ? `${base} (${suffix})` : `${base.slice(0, dot)} (${suffix})${base.slice(dot)}`;
    }
    used.add(name.toLowerCase());
    const filename = encoder.encode(name);
    const bytes = new Uint8Array(await readFile(file));
    if (offset + bytes.length + filename.length + 30 > limit || filename.length > 65535) {
      throw new Error('O lote ultrapassa o tamanho máximo de um ZIP. Baixe as fotos individualmente.');
    }
    let crc = 0xffffffff;
    for (const byte of bytes) crc = table[(crc ^ byte) & 0xff] ^ (crc >>> 8);
    crc = (crc ^ 0xffffffff) >>> 0;

    const entry = new Uint8Array(30 + filename.length);
    const local = new DataView(entry.buffer);
    local.setUint32(0, 0x04034b50, true);
    local.setUint16(4, 20, true);
    local.setUint16(6, 0x0800, true);
    local.setUint16(12, 0x0021, true);
    local.setUint32(14, crc, true);
    local.setUint32(18, bytes.length, true);
    local.setUint32(22, bytes.length, true);
    local.setUint16(26, filename.length, true);
    entry.set(filename, 30);

    const central = new Uint8Array(46 + filename.length);
    const record = new DataView(central.buffer);
    record.setUint32(0, 0x02014b50, true);
    record.setUint16(4, 20, true);
    central.set(entry.subarray(4, 28), 6);
    record.setUint32(42, offset, true);
    central.set(filename, 46);
    directory.push(central);
    dirSize += central.length;
    offset += entry.length + bytes.length;
    await write(entry);
    await write(bytes);
    progress(index + 1, files.length);
  }
  if (dirSize + offset + 22 > limit) throw new Error('O lote ultrapassa o tamanho máximo de um ZIP.');
  for (const record of directory) await write(record);
  const end = new DataView(new ArrayBuffer(22));
  end.setUint32(0, 0x06054b50, true);
  end.setUint16(8, files.length, true);
  end.setUint16(10, files.length, true);
  end.setUint32(12, dirSize, true);
  end.setUint32(16, offset, true);
  await write(new Uint8Array(end.buffer));
}
