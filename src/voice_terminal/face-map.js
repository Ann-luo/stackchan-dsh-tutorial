// face-map.js — 2.16 Q 版表情的角色映射
// 21 个官方 emotion 名被分成 3 组 x 7，每组对应一个角色的 7 个常用表情。
// 名字只是设备查表用的 key；真正的图在 assets216 里按角色写入。
const fs = require('fs');
const path = require('path');

const CATEGORIES = ['idle', 'happy', 'thinking', 'sad', 'angry', 'shy', 'surprised'];

let MAP = null;
try {
  MAP = JSON.parse(fs.readFileSync(path.join(__dirname, 'qface-map.json'), 'utf8'));
} catch (e) {}

const SLOT_GROUPS = {};
if (MAP && Array.isArray(MAP.roles)) {
  for (const role of MAP.roles) {
    const group = {};
    for (const cat of CATEGORIES) group[cat] = role.slots && role.slots[cat] && role.slots[cat].name;
    SLOT_GROUPS[role.role] = group;
  }
}

// 逻辑表情 → 7 类之一。网关自己会发标准情绪名；模型偶尔写 [face:xxx] 也走这里。
// 没进 7 类的情绪就近落到最接近的一张。
const FACE_CATEGORY = {
  neutral: 'idle', idle: 'idle', winking: 'idle', cool: 'idle', relaxed: 'idle', confident: 'idle', sleepy: 'idle',
  happy: 'happy', laughing: 'happy', funny: 'happy', delicious: 'happy', silly: 'happy', loving: 'happy', doting: 'happy',
  thinking: 'thinking', confused: 'thinking',
  sad: 'sad', crying: 'sad',
  angry: 'angry',
  embarrassed: 'shy', shy: 'shy', kissy: 'shy',
  surprised: 'surprised', shocked: 'surprised',
};

function faceSlot(role, face) {
  const group = SLOT_GROUPS[role] || SLOT_GROUPS['角色A'];
  if (!group) return face;
  const category = FACE_CATEGORY[face] || 'idle';
  return group[category] || group.idle || face;
}

module.exports = { CATEGORIES, FACE_CATEGORY, SLOT_GROUPS, faceSlot, MAP };
