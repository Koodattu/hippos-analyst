const horsesKey = 'hippos.saved-horses.v1';
const peopleKey = 'hippos.saved-people.v1';
const horseId = id => typeof id === 'string' && /^\d{1,30}$/.test(id);
// A driver and a trainer with the same ID are one person. Older lists may hold both.
const personRole = role => ['person','driver','trainer'].includes(role);
const personKey = person => JSON.stringify([personRole(person.role) ? 'person' : person.role, person.id]);
export const samePerson = (a, b) => personKey(a) === personKey(b);

export function followedQuery(today, horses, people) {
  const params = new URLSearchParams({today});
  for (const id of horses) params.append('horse', id);
  for (const {role, id} of people) params.append(personRole(role) ? 'person' : role, id);
  return params;
}

function validPerson(person) {
  return person && ['driver','trainer','owner','breeder'].includes(person.role)
    && typeof person.id === 'string' && person.id.length > 0 && typeof person.name === 'string';
}

function readList(storage, key, valid, identity) {
  try {
    const items = JSON.parse(storage.getItem(key) || '[]');
    if (!Array.isArray(items) || items.length > 100 || !items.every(valid)) throw Error('invalid');
    return { items: [...new Map(items.map(item => [identity(item), item])).values()], error: false };
  } catch {
    return { items: [], error: true };
  }
}

export function loadSaved(storage) {
  const {items, error} = readList(storage, horsesKey, horseId, id => id);
  return {ids: items, error};
}

export function loadPeople(storage) {
  return readList(storage, peopleKey, validPerson, personKey);
}

function writeToggle(storage, key, items, item, matches) {
  const next = items.some(matches) ? items.filter(value => !matches(value)) : [...items, item];
  if (next.length > 100) throw Error('limit');
  storage.setItem(key, JSON.stringify(next));
  return next;
}

export function toggleSaved(storage, id) {
  const current = loadSaved(storage);
  if (current.error || !horseId(id)) throw Error('storage');
  return writeToggle(storage, horsesKey, current.ids, id, value => value === id);
}

export function togglePerson(storage, person) {
  const current = loadPeople(storage);
  if (current.error || !validPerson(person)) throw Error('storage');
  return writeToggle(storage, peopleKey, current.items, person, value => samePerson(value, person));
}
