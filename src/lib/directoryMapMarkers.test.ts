import { describe, expect, it } from "vitest"

import type { ProviderAvailability } from "../api/client"
import {
  directoryMaxMarkersForZoom,
  groupDirectoryMarkers,
  selectDirectoryProvidersForRender,
} from "../components/map/RouteMap"

function mockProvider(id: string, lat: number, lng: number): ProviderAvailability {
  return {
    id,
    name: `Provider ${id}`,
    providerKind: "directory",
    contactStatus: "directory_only",
    location: { lat, lng },
    specialties: ["mechanic"],
    status: "offline",
  }
}

function mockMap(zoom: number, south: number, west: number, north: number, east: number) {
  const bounds = {
    getSouth: () => south,
    getWest: () => west,
    getNorth: () => north,
    getEast: () => east,
    pad: () => bounds,
    contains: ([lat, lng]: [number, number]) => lat >= south && lat <= north && lng >= west && lng <= east,
  }
  return {
    getZoom: () => zoom,
    getBounds: () => bounds,
  }
}

describe("directoryMaxMarkersForZoom", () => {
  it("allows more markers at city zoom than country zoom", () => {
    expect(directoryMaxMarkersForZoom(6)).toBeLessThan(directoryMaxMarkersForZoom(12))
  })

  it("uses regional and city caps", () => {
    expect(directoryMaxMarkersForZoom(7)).toBe(80)
    expect(directoryMaxMarkersForZoom(9)).toBe(100)
    expect(directoryMaxMarkersForZoom(12)).toBe(140)
  })
})

describe("selectDirectoryProvidersForRender", () => {
  it("keeps all viewport providers at city zoom when under cap", () => {
    const providers = Array.from({ length: 90 }, (_, index) =>
      mockProvider(String(index), 48.62 + index * 0.001, 22.28),
    )
    const map = mockMap(12, 48.5, 22.0, 48.8, 22.5)
    const visible = selectDirectoryProvidersForRender(providers, map as never)
    expect(visible.length).toBe(90)
  })

  it("samples only within viewport at regional zoom, not globally", () => {
    const westUkraine = Array.from({ length: 300 }, (_, index) =>
      mockProvider(`w-${index}`, 48.6 + (index % 20) * 0.002, 22.2 + Math.floor(index / 20) * 0.01),
    )
    const eastUkraine = Array.from({ length: 300 }, (_, index) =>
      mockProvider(`e-${index}`, 48.6 + (index % 20) * 0.002, 36.2 + Math.floor(index / 20) * 0.01),
    )
    const providers = [...westUkraine, ...eastUkraine]
    const map = mockMap(9, 48.4, 22.0, 48.9, 22.6)
    const visible = selectDirectoryProvidersForRender(providers, map as never)
    expect(visible.length).toBeLessThanOrEqual(100)
    expect(visible.every((item) => String(item.id).startsWith("w-"))).toBe(true)
  })
})

describe("directory marker grouping", () => {
  const providers = [
    mockProvider("tow", 48.62, 22.28),
    mockProvider("battery", 48.625, 22.285),
    mockProvider("far", 48.82, 22.52),
  ]
  const mapFor = (zoom: number) => ({
    ...mockMap(zoom, 48, 22, 50, 25),
    project: ([lat, lng]: [number, number]) => ({ x: (lng - 22.2) * 500, y: (lat - 48.5) * 500 }),
  }) as never

  it("keeps the count of nearby services in a cluster, leaving isolated icons distinct", () => {
    const result = groupDirectoryMarkers(providers, mapFor(9))
    expect(result).toEqual([
      expect.objectContaining({ kind: "cluster", count: 2, point: expect.objectContaining({ lat: expect.closeTo(48.6225), lng: expect.closeTo(22.2825) }) }),
      expect.objectContaining({ kind: "provider", provider: providers[2] }),
    ])
  })

  it("merges adjacent grid badges when their visual boxes would overlap", () => {
    const crowded = [
      mockProvider("left-a", 48.62, 22.289),
      mockProvider("left-b", 48.62, 22.294),
      mockProvider("right-a", 48.62, 22.298),
      mockProvider("right-b", 48.62, 22.301),
      mockProvider("far", 48.82, 22.52),
    ]
    expect(groupDirectoryMarkers(crowded, mapFor(9))).toEqual([
      expect.objectContaining({ kind: "cluster", count: 4 }),
      expect.objectContaining({ kind: "provider", provider: crowded[4] }),
    ])
  })

  it("shows individual service icons at street zoom", () => {
    expect(groupDirectoryMarkers(providers, mapFor(13))).toEqual(
      providers.map((provider) => ({ kind: "provider", provider })),
    )
  })
})
