export interface RouteLocation {
  latitude: number
  longitude: number
  displayName: string
}

export interface RoutedAlternative {
  id: number
  distanceMeters: number
  durationSeconds: number
  coordinates: [number, number][]
}

interface GeocodingResult {
  lat: string
  lon: string
  display_name: string
  name?: string
  addresstype?: string
}

interface GeocodingCandidate extends RouteLocation {
  name: string
  addressType: string
}

const GEOCODING_URL = 'https://nominatim.openstreetmap.org/search'
const ROUTING_URL = 'https://router.project-osrm.org/route/v1/driving'
const GEOCODING_INTERVAL_MS = 1100
const MAX_ROUTE_SNAP_DISTANCE_METERS = 2000
let lastGeocodingRequestAt = 0

export const MUMBAI_METRO_BOUNDS = {
  south: 18.75,
  north: 19.5,
  west: 72.65,
  east: 73.25,
}

export async function geocodeAddress(query: string): Promise<RouteLocation> {
  const waitMilliseconds = Math.max(
    0,
    GEOCODING_INTERVAL_MS - (Date.now() - lastGeocodingRequestAt),
  )
  if (waitMilliseconds > 0) {
    await new Promise((resolve) => window.setTimeout(resolve, waitMilliseconds))
  }
  lastGeocodingRequestAt = Date.now()

  const parameters = new URLSearchParams({
    format: 'jsonv2',
    addressdetails: '1',
    countrycodes: 'in',
    layer: 'address',
    limit: '5',
    q: query,
    viewbox: [
      MUMBAI_METRO_BOUNDS.west,
      MUMBAI_METRO_BOUNDS.north,
      MUMBAI_METRO_BOUNDS.east,
      MUMBAI_METRO_BOUNDS.south,
    ].join(','),
    bounded: '1',
  })
  const requestUrl = `${GEOCODING_URL}?${parameters}`
  const response = await fetch(requestUrl)

  if (!response.ok) {
    throw new Error(`Location search failed (${response.status} ${response.statusText}).`)
  }

  const results: unknown = await response.json()
  if (!Array.isArray(results)) {
    throw new Error('Location search returned an invalid response.')
  }

  const candidates = results
    .map(parseGeocodingResult)
    .filter((location): location is GeocodingCandidate => location !== null)
  const inBounds = candidates.filter(isWithinMumbaiBounds)
  const location = inBounds
    .filter((candidate) => matchesQuery(candidate, query))
    .sort((left, right) =>
      addressTypeRank(left.addressType) - addressTypeRank(right.addressType) ||
      placeNameMatchRank(left.name, query) - placeNameMatchRank(right.name, query),
    )[0]

  if (!location) {
    if (candidates.length > 0 && inBounds.length === 0) {
      throw new Error(
        `"${query}" resolved outside the supported Mumbai metropolitan area. Choose a Mumbai, Navi Mumbai, or Thane location.`,
      )
    }
    throw new Error(
      `No matching Mumbai-area location found for "${query}". Try a suburb or landmark name.`,
    )
  }

  return location
}

function parseGeocodingResult(value: unknown): GeocodingCandidate | null {
  if (!isRecord(value)) {
    return null
  }
  const result = value as Partial<GeocodingResult>
  const latitude = Number(result.lat)
  const longitude = Number(result.lon)
  if (
    !Number.isFinite(latitude) ||
    latitude < -90 ||
    latitude > 90 ||
    !Number.isFinite(longitude) ||
    longitude < -180 ||
    longitude > 180 ||
    typeof result.display_name !== 'string'
  ) {
    return null
  }

  return {
    latitude,
    longitude,
    displayName: result.display_name,
    name: typeof result.name === 'string'
      ? result.name
      : result.display_name.split(',')[0].trim(),
    addressType: typeof result.addresstype === 'string' ? result.addresstype : '',
  }
}

export async function fetchAlternativeRoutes(
  origin: RouteLocation,
  destination: RouteLocation,
): Promise<RoutedAlternative[]> {
  assertWithinMumbaiBounds(origin)
  assertWithinMumbaiBounds(destination)

  const coordinates = [
    formatOsrmCoordinate(origin),
    formatOsrmCoordinate(destination),
  ].join(';')
  const parameters = new URLSearchParams({
    alternatives: '3',
    geometries: 'geojson',
    overview: 'full',
    steps: 'false',
  })
  const requestUrl = `${ROUTING_URL}/${coordinates}?${parameters}`
  const response = await fetch(requestUrl)

  if (!response.ok) {
    throw new Error(`Route request failed (${response.status} ${response.statusText}).`)
  }

  const result: unknown = await response.json()
  if (!isRecord(result) || result.code !== 'Ok' || !Array.isArray(result.routes)) {
    if (isRecord(result) && result.code === 'NoRoute') {
      throw new Error('No driving route was found between those locations.')
    }
    throw new Error('Routing provider returned an invalid response.')
  }

  const routes = result.routes
    .slice(0, 3)
    .map(parseOsrmRoute)
    .filter((route): route is RoutedAlternative => route !== null)
    .map((route, id) => ({ ...route, id }))

  if (routes.length === 0) {
    throw new Error('Routing provider did not return any usable route alternatives.')
  }

  for (const route of routes) {
    const [startLongitude, startLatitude] = route.coordinates[0]
    const [endLongitude, endLatitude] = route.coordinates[route.coordinates.length - 1]
    if (
      haversineDistance(origin.latitude, origin.longitude, startLatitude, startLongitude) >
        MAX_ROUTE_SNAP_DISTANCE_METERS ||
      haversineDistance(
        destination.latitude,
        destination.longitude,
        endLatitude,
        endLongitude,
      ) > MAX_ROUTE_SNAP_DISTANCE_METERS
    ) {
      throw new Error(
        'Routing provider returned a route that does not start and end near the selected locations.',
      )
    }
  }
  return routes
}

function formatOsrmCoordinate(location: RouteLocation): string {
  return `${location.longitude},${location.latitude}`
}

function isWithinMumbaiBounds(location: RouteLocation): boolean {
  return (
    location.latitude >= MUMBAI_METRO_BOUNDS.south &&
    location.latitude <= MUMBAI_METRO_BOUNDS.north &&
    location.longitude >= MUMBAI_METRO_BOUNDS.west &&
    location.longitude <= MUMBAI_METRO_BOUNDS.east
  )
}

function assertWithinMumbaiBounds(location: RouteLocation): void {
  if (!isWithinMumbaiBounds(location)) {
    throw new Error(
      `“${location.displayName}” is outside the supported Mumbai metropolitan area. Search within Mumbai, Navi Mumbai, or Thane.`,
    )
  }
}

function matchesQuery(candidate: GeocodingCandidate, query: string): boolean {
  const ignoredTerms = new Set([
    'at',
    'city',
    'district',
    'in',
    'india',
    'maharashtra',
    'metropolitan',
    'near',
    'region',
    'subdistrict',
    'the',
  ])
  const allTerms = normalizeSearchText(query)
    .split(' ')
    .filter((term) => term.length > 0 && !ignoredTerms.has(term))
  const placeTerms = allTerms.filter((term) => term !== 'mumbai')
  const nameQuery = (placeTerms.length > 0 ? placeTerms : allTerms).join(' ')
  const normalizedDisplayName = normalizeSearchText(candidate.displayName)
  const normalizedResultName = normalizeSearchText(candidate.name)
  return (
    allTerms.length > 0 &&
    allTerms.every((term) => normalizedDisplayName.includes(term)) &&
    (normalizedResultName === nameQuery ||
      normalizedResultName.startsWith(`${nameQuery} `) ||
      nameQuery.startsWith(`${normalizedResultName} `))
  )
}

function placeNameMatchRank(name: string, query: string): number {
  const ignoredTerms = new Set([
    'at',
    'city',
    'district',
    'in',
    'india',
    'maharashtra',
    'metropolitan',
    'mumbai',
    'near',
    'region',
    'subdistrict',
    'the',
  ])
  const placeTerms = normalizeSearchText(query)
    .split(' ')
    .filter((term) => term.length > 0 && !ignoredTerms.has(term))
  const nameQuery = placeTerms.join(' ')
  const normalizedName = normalizeSearchText(name)
  if (normalizedName === nameQuery) {
    return 0
  }
  if (normalizedName.startsWith(`${nameQuery} `)) {
    return 1
  }
  return 2
}

function addressTypeRank(addressType: string): number {
  const placeTypes = new Set([
    'borough',
    'city',
    'city_district',
    'hamlet',
    'locality',
    'municipality',
    'neighbourhood',
    'quarter',
    'suburb',
    'town',
    'village',
  ])
  return placeTypes.has(addressType) ? 0 : 1
}

function normalizeSearchText(value: string): string {
  return value
    .normalize('NFKC')
    .toLocaleLowerCase()
    .replace(/[^\p{L}\p{N}]+/gu, ' ')
    .trim()
}

function haversineDistance(
  latitude1: number,
  longitude1: number,
  latitude2: number,
  longitude2: number,
): number {
  const radians = (degrees: number) => (degrees * Math.PI) / 180
  const latitudeDelta = radians(latitude2 - latitude1)
  const longitudeDelta = radians(longitude2 - longitude1)
  const value =
    Math.sin(latitudeDelta / 2) ** 2 +
    Math.cos(radians(latitude1)) *
      Math.cos(radians(latitude2)) *
      Math.sin(longitudeDelta / 2) ** 2
  return 6_371_000 * 2 * Math.atan2(Math.sqrt(value), Math.sqrt(1 - value))
}

function parseOsrmRoute(value: unknown): RoutedAlternative | null {
  if (!isRecord(value) || !isRecord(value.geometry)) {
    return null
  }
  const coordinates = value.geometry.coordinates
  if (
    typeof value.distance !== 'number' ||
    !Number.isFinite(value.distance) ||
    value.distance < 0 ||
    typeof value.duration !== 'number' ||
    !Number.isFinite(value.duration) ||
    value.duration < 0 ||
    !Array.isArray(coordinates) ||
    coordinates.length < 2
  ) {
    return null
  }

  const validCoordinates: [number, number][] = []
  for (const coordinate of coordinates) {
    if (
      !Array.isArray(coordinate) ||
      typeof coordinate[0] !== 'number' ||
      !Number.isFinite(coordinate[0]) ||
      coordinate[0] < -180 ||
      coordinate[0] > 180 ||
      typeof coordinate[1] !== 'number' ||
      !Number.isFinite(coordinate[1]) ||
      coordinate[1] < -90 ||
      coordinate[1] > 90
    ) {
      return null
    }
    validCoordinates.push([coordinate[0], coordinate[1]])
  }

  return {
    id: 0,
    distanceMeters: value.distance,
    durationSeconds: value.duration,
    coordinates: validCoordinates,
  }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null
}
