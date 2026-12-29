import { mkdirSync, readFileSync, renameSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';

/** 房间订阅表（宿主无关）：stateDir/subscriptions.json 的加载、清洗与保存。 */
export class SubscriptionStore {
  constructor(stateDir, normalizeRoom) {
    this.dir = String(stateDir || '');
    this.file = join(this.dir, 'subscriptions.json');
    this.normalize = normalizeRoom;
    this.data = {};
    let loaded = false;
    try {
      this.data = this.sanitize(JSON.parse(readFileSync(this.file, 'utf8')));
      loaded = true;
    } catch {
      this.data = {};
    }
    if (loaded) this.save();
  }

  sanitize(raw) {
    const out = {};
    if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return out;
    for (const [key, value] of Object.entries(raw)) {
      const room = this.normalize(key);
      if (!room) continue;
      const ids = out[room] || (out[room] = []);
      for (const item of Array.isArray(value) ? value : []) {
        const id = String(item || '').trim();
        if (id && !ids.includes(id)) ids.push(id);
      }
    }
    return out;
  }

  save() {
    try {
      mkdirSync(this.dir, { recursive: true });
      const temp = this.file + '.tmp';
      writeFileSync(temp, JSON.stringify(this.data));
      renameSync(temp, this.file);
    } catch {}
  }

  rooms() {
    return this.data;
  }

  subs(room) {
    return Array.isArray(this.data[room]) ? this.data[room] : [];
  }

  subscribe(room, id) {
    if (!room) return;
    const list = this.subs(room);
    if (!list.includes(id)) {
      list.push(id);
      this.data[room] = list;
      this.save();
    }
  }

  managed(id) {
    for (const room of Object.keys(this.data)) {
      if (this.subs(room).includes(id)) return true;
    }
    return false;
  }

  set(room, ids) {
    this.data[room] = ids;
    this.save();
  }

  remove(room) {
    delete this.data[room];
    this.save();
  }
}
