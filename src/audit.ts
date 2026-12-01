import { destinationName } from './regions';
import { CITIES } from './data/cities';
import { AGENCY_STATUS_LABELS, climateFor, climateLabel, climateSourceKind, gridElevationMismatch } from './climate';
import { displayCountry, escapeHtml, signedDegrees } from './format';
import type { AgencyReviewStatus, ClimateSource } from './types';

export type AuditFilter = 'all' | 'station' | 'mixed' | 'grid' | AgencyReviewStatus;
export const sourceCounts = CITIES.reduce((counts, city) => {
  counts[climateSourceKind(climateFor(city.name))]++; return counts;
}, { station: 0, mixed: 0, grid: 0 });

export function auditDestinations(query: string, filter: AuditFilter) {
  const text = query.trim().toLocaleLowerCase();
  return CITIES.filter(city => {
    const climate = climateFor(city.name);
    return (filter === 'all' || climateSourceKind(climate) === filter || climate.agencyReview?.status === filter)
      && `${city.name} ${destinationName(city)} ${city.region ?? ''} ${displayCountry(city.country)} ${climate.referenceLabel ?? ''} ${climate.agencyReview?.agency ?? ''}`.toLocaleLowerCase().includes(text);
  }).sort((a, b) => a.name.localeCompare(b.name));
}

const factor = (source: ClimateSource): string => source.kind === 'grid'
  ? `Regional grid estimate${!source.gridAdjustment ? '' : source.gridAdjustment.excludedReason ? ' · not adjusted'
    : ` · highs adjusted ${signedDegrees(source.gridAdjustment.elevationDeltaC + source.gridAdjustment.highBiasOffsetC)}`}`
  : `${source.stationName} · ${Math.floor(Math.min(...source.coverage.map(month => month.days / month.expectedDays)) * 100)}% minimum monthly coverage`;

export function auditRows(query: string, filter: AuditFilter): string {
  const cities = auditDestinations(query, filter);
  return cities.map(city => {
    const climate = climateFor(city.name), kind = climateSourceKind(climate), mismatch = gridElevationMismatch(climate);
    return `<button type="button" class="audit-row" data-audit-city="${escapeHtml(city.name)}" aria-haspopup="dialog" aria-label="Inspect ${escapeHtml(destinationName(city))}. ${climateLabel(climate)}."><span class="audit-row-heading"><strong>${escapeHtml(destinationName(city))}</strong><span class="audit-source source-${kind}">${climateLabel(climate)}</span></span><span class="audit-locality">${escapeHtml(displayCountry(city.country))}${climate.referenceLabel ? ` · ${escapeHtml(climate.referenceLabel)}` : ''}</span><span><b>Temperature</b> ${escapeHtml(factor(climate.sources.temperature))}</span><span><b>Precipitation</b> ${escapeHtml(factor(climate.sources.precipitation))}</span>${climate.agencyReview?.status ? `<span class="agency-flag agency-${climate.agencyReview.status}"><b>${AGENCY_STATUS_LABELS[climate.agencyReview.status]}</b> · ${escapeHtml(climate.agencyReview.agency)}</span>` : ''}${mismatch !== null ? '<span class="terrain-flag">Grid terrain differs by at least 300 m</span>' : ''}</button>`;
  }).join('') || '<p class="audit-empty">No destinations match. Try another name or source filter.</p>';
}

export const auditContent = `<h2 id="audit-title">Climate data audit</h2><p class="audit-intro">All ${CITIES.length} destinations, including those outside your top picks. Inspect a place for its station, sample coverage, original files and agency access requirements.</p><div class="audit-counts"><span><strong>${sourceCounts.station}</strong> Station data</span><span><strong>${sourceCounts.mixed}</strong> Mixed sources</span><span><strong>${sourceCounts.grid}</strong> Regional grids</span></div><p class="audit-policy">1991–2020 baseline · stations within 15 km and 150 m · at least 80% of days in every calendar month. Source quality is separate from your match score. Access labels describe the reviewed agency route; other sources may exist.</p><div class="audit-controls"><div class="field"><label for="audit-search">Find a destination</label><input type="search" id="audit-search" placeholder="City, country, area or agency" /></div><div class="field"><label for="audit-filter">Data status</label><select id="audit-filter"><option value="all">All sources</option><option value="station">Station data</option><option value="mixed">Mixed sources</option><option value="grid">Regional grids</option>${Object.entries(AGENCY_STATUS_LABELS).filter(([status]) => status !== 'imported').map(([status, label]) => `<option value="${status}">${label} (${CITIES.filter(city => climateFor(city.name).agencyReview?.status === status).length})</option>`).join('')}</select></div></div><p id="audit-count" class="audit-count" role="status" aria-live="polite">${CITIES.length} destinations</p><div id="audit-list" class="audit-list">${auditRows('', 'all')}</div>`;
