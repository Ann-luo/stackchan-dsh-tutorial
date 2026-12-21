import assert from 'node:assert/strict'

import { CATEGORIES, FACE_CATEGORY, MAP, SLOT_GROUPS, faceSlot } from '../face-map.js'

let passed = 0
function check(condition, message) {
  assert.ok(condition, message)
  passed++
}

const OFFICIAL = [
  'neutral', 'happy', 'laughing', 'funny', 'sad', 'angry', 'crying', 'loving',
  'embarrassed', 'surprised', 'shocked', 'thinking', 'winking', 'cool', 'relaxed',
  'delicious', 'kissy', 'confident', 'sleepy', 'silly', 'confused',
]

try {
  check(!!MAP, 'qface-map.json missing or invalid')
  check(MAP.roles.length === 3, 'expected 3 roles')
  check(CATEGORIES.length === 7, 'expected 7 categories')
  const names = []
  for (const role of MAP.roles) {
    check(!!SLOT_GROUPS[role.role], `missing slot group ${role.role}`)
    check(Object.keys(SLOT_GROUPS[role.role]).length === 7, `${role.role} should have 7 slots`)
    for (const cat of CATEGORIES) {
      const name = SLOT_GROUPS[role.role][cat]
      check(typeof name === 'string' && name.length > 0, `${role.role}/${cat} has no slot name`)
      names.push(name)
    }
  }
  check(new Set(names).size === 21, 'slot names must be 21 unique names')
  check(OFFICIAL.every((name) => names.includes(name)), 'all official emotion names must be used')
  check(names.every((name) => OFFICIAL.includes(name)), 'slot names must be official emotion names')
  check(
    OFFICIAL.every((name) => typeof FACE_CATEGORY[name] === 'string'),
    'every official emotion must map to a category',
  )

  check(faceSlot('角色A', 'happy') === 'happy', '角色A happy mapping')
  check(faceSlot('角色A', 'loving') === 'happy', 'loving should fall back to happy')
  check(faceSlot('角色A', 'sleepy') === 'neutral', 'sleepy should fall back to idle')
  check(faceSlot('角色B', 'happy') === 'laughing', '角色B happy mapping')
  check(faceSlot('角色B', 'thinking') === 'winking', '角色B thinking mapping')
  check(faceSlot('角色B', 'loving') === 'laughing', '角色B loving mapping')
  check(faceSlot('角色C', 'happy') === 'silly', '角色C happy mapping')
  check(faceSlot('角色C', 'angry') === 'loving', '角色C angry mapping')
  check(faceSlot('角色C', 'surprised') === 'confident', '角色C surprised mapping')
  for (const role of ['角色A', '角色B', '角色C']) {
    for (const name of OFFICIAL) {
      check(
        Object.values(SLOT_GROUPS[role]).includes(faceSlot(role, name)),
        `${role}/${name} mapped outside its group`,
      )
    }
  }
  console.log(`qface face map tests — ${passed} passed, 0 failed`)
} catch (error) {
  console.error('qface face map tests — FAIL:', error?.message || error)
  process.exitCode = 1
}
