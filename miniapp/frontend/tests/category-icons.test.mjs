import { test } from 'node:test'
import assert from 'node:assert/strict'
import { House, Tag } from '@phosphor-icons/react'
import { categoryIcon } from '../src/nexus/categoryIcons.js'
import { plain } from '../src/shell/logic.js'

test('home is a house under every name it has in the data, an unknown category is a tag', () => {
  for (const name of ['🏠 Жильё', '🏠 Жилье', '🏠 Дом', 'Дом']) assert.equal(categoryIcon(plain(name)), House, name)
  assert.equal(categoryIcon('Такого нет'), Tag)
})
