"use client";

import { useMemo, useState } from "react";
import type { LocalSearchAd } from "@/types/api";
import { formatNumeric } from "@/lib/format";

type RecordValue = Record<string, unknown>;
type DeliveryRow = { country: string; age: string; gender: string; reach: number };

function record(value: unknown): value is RecordValue {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

function count(value: unknown): value is number {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 0;
}

function text(value: unknown): string {
  return typeof value === "string" || typeof value === "number" ? String(value) : "";
}

export function deliveryRows(ad: LocalSearchAd): DeliveryRow[] {
  const rows: DeliveryRow[] = [];
  const source = ad.age_country_gender_reach_breakdown ?? ad.eu_demographic_breakdown ?? [];
  const countries: RecordValue[] = Array.isArray(source) ? source : Object.entries(source).flatMap(([code, value]): RecordValue[] => {
    if (Array.isArray(value)) return [{ country: code, age_gender_breakdowns: value }];
    return record(value) ? [{ country: code, ...value }] : [];
  });
  for (const country of countries) {
    if (!Array.isArray(country.age_gender_breakdowns)) {
      if (count(country.reach) && text(country.country) && text(country.age_range) && text(country.gender)) {
        rows.push({ country: regionLabel(text(country.country)), age: text(country.age_range), gender: text(country.gender), reach: country.reach });
      }
      continue;
    }
    for (const group of country.age_gender_breakdowns) {
      if (!record(group)) continue;
      for (const gender of ["male", "female", "unknown"] as const) {
        const reach = group[gender];
        if (!count(reach)) continue;
        rows.push({ country: regionLabel(text(country.country)), age: text(group.age_range), gender, reach });
      }
    }
  }
  return rows;
}

function locationLabel(value: RecordValue | string): string {
  if (typeof value === "string") return value;
  const name = text(value.name) || text(value.country) || text(value.region) || text(value.city);
  const type = text(value.type);
  return [name, type].filter(Boolean).join(" · ") || "Vị trí không có tên từ nguồn";
}

function regionLabel(value: string): string {
  const code = value.trim().toUpperCase();
  return code === "GB" ? "UK" : code;
}

function sourceSeries(value: unknown): { label: string; value: number }[] {
  if (record(value)) return Object.entries(value).flatMap(([label, reach]) => count(reach) ? [{ label: regionLabel(label), value: reach }] : []);
  if (!Array.isArray(value)) return [];
  return value.flatMap((item: unknown) => {
    if (!record(item)) return [];
    const label = text(item.location) || text(item.scope) || text(item.country) || text(item.key) || text(item.age) || text(item.age_range) || text(item.gender);
    const reach = item.total_reach ?? item.reach ?? item.value;
    return label && count(reach) ? [{ label: regionLabel(label), value: reach }] : [];
  });
}

function ReachChart({ title, data, note }: { title: string; data: { label: string; value: number }[]; note?: string }) {
  if (!data.length) return null;
  const maximum = Math.max(1, ...data.map((item) => item.value));
  const height = Math.max(110, data.length * 31 + 30);
  return (
    <figure className="min-w-0 rounded-lg border border-zinc-200 p-4">
      <figcaption className="mb-3 text-xs font-semibold text-zinc-900">{title}</figcaption>
      <svg role="img" aria-label={title} viewBox={`0 0 460 ${height}`} className="w-full">
        <line x1="100" x2="100" y1="0" y2={height - 20} stroke="#d4d4d8" />
        {data.map((item, index) => (
          <g key={`${item.label}-${index}`}>
            <text x="92" y={index * 31 + 17} textAnchor="end" fontSize="11" fill="#52525b">{item.label.slice(0, 18)}</text>
            <rect x="101" y={index * 31 + 3} height="19" width={item.value / maximum * 280} fill="#0866FF" rx="3" />
            <text x={Math.min(390, 108 + item.value / maximum * 280)} y={index * 31 + 17} fontSize="11" fill="#18181b">{formatNumeric(item.value)}</text>
          </g>
        ))}
        <text x="100" y={height - 4} fontSize="10" fill="#71717a">0</text>
      </svg>
      {note && <p className="mt-2 text-[11px] text-zinc-500">{note}</p>}
    </figure>
  );
}

export function AudienceTargeting({ ad }: { ad: LocalSearchAd }) {
  const ages = ad.target_ages?.join(" – ") || [ad.target_age_min, ad.target_age_max].filter((age) => age != null).join(" – ");
  const gender = ({ all: "Tất cả", men: "Nam", women: "Nữ" } as Record<string, string>)[ad.target_gender?.toLowerCase() ?? ""] ?? ad.target_gender;
  const locations = ad.target_locations?.length ? ad.target_locations : ad.included_locations;
  if (!ages && !gender && !locations?.length && !ad.excluded_locations?.length && !ad.target_countries?.length && !ad.target_regions?.length) return null;
  return (
    <section className="space-y-3 rounded-xl border border-zinc-200 bg-white p-5">
      <h2 className="text-sm font-semibold text-zinc-950">Đối tượng nhắm mục tiêu</h2>
      <dl className="grid grid-cols-2 gap-3 text-xs">
        <div><dt className="text-zinc-500">Độ tuổi mục tiêu</dt><dd className="mt-1 font-medium">{ages || "Nguồn chưa cung cấp"}</dd></div>
        <div><dt className="text-zinc-500">Giới tính mục tiêu</dt><dd className="mt-1 font-medium">{gender || "Nguồn chưa cung cấp"}</dd></div>
      </dl>
      {ad.target_countries?.length ? <p>Quốc gia mục tiêu · {ad.target_countries.join(", ")}</p> : null}
      {!!locations?.length && (
        <div className="overflow-x-auto"><table className="w-full text-left text-xs"><caption className="mb-2 text-left text-zinc-500">Vị trí nhắm mục tiêu do nguồn công bố</caption>
          <thead><tr className="border-b border-zinc-100"><th className="py-2 font-medium">Quốc gia / tỉnh, thành / khu vực</th><th className="py-2 font-medium">Phạm vi</th></tr></thead>
          <tbody>{locations.map((location, index) => <tr key={index} className="border-b border-zinc-100 last:border-0"><td className="py-2">{locationLabel(location)}</td><td>{typeof location === "object" && location.excluded === true ? "Loại trừ" : typeof location === "object" && location.excluded === false ? "Bao gồm" : "Nguồn không nêu"}</td></tr>)}</tbody>
        </table></div>
      )}
      {!!ad.excluded_locations?.length && <p className="text-xs text-zinc-600">Vị trí bị loại trừ: {ad.excluded_locations.map(locationLabel).join(", ")}</p>}
      {!!ad.target_regions?.length && <p>Khu vực mục tiêu · {ad.target_regions.map(locationLabel).join(", ")}</p>}
      {ad.regional_audience?.filter((region) => region.scope !== "EU").map((region) => <details key={region.scope} className="text-xs text-zinc-600"><summary>Targeting · {region.scope}</summary><p className="mt-2">Tuổi: {[region.target_age_min, region.target_age_max].filter((value) => value != null).join(" – ") || "Chưa có dữ liệu"} · Giới tính: {region.target_gender || "Chưa có dữ liệu"}</p><p className="mt-1">{region.target_locations?.map(locationLabel).join(", ") || "Chưa có vị trí mục tiêu"}</p></details>)}
      <p className="text-[11px] text-zinc-500">Targeting là đối tượng được chọn; không xác nhận những người đã xem quảng cáo.</p>
    </section>
  );
}

export function AdvertiserTransparency({ ad }: { ad: LocalSearchAd }) {
  const payers = Array.isArray(ad.beneficiary_payers) ? ad.beneficiary_payers : ad.beneficiary_payers ? [ad.beneficiary_payers] : [];
  const info = ad.advertiser_information;
  if (!payers.length && !info && !ad.paid_for_by && !ad.beneficiary && !ad.payer && !ad.beneficiaries?.length && !ad.payers?.length) return null;
  return (
    <section className="space-y-3 rounded-xl border border-zinc-200 bg-white p-5 text-xs">
      <h2 className="text-sm font-semibold text-zinc-950">Minh bạch nhà quảng cáo</h2>
      {payers.map((payer, index) => <dl key={index} className="grid grid-cols-2 gap-3">
        <div><dt className="text-zinc-500">Bên hưởng lợi</dt><dd className="mt-1 break-words">{text(payer.beneficiary) || "Nguồn chưa cung cấp"}</dd></div>
        <div><dt className="text-zinc-500">Bên thanh toán</dt><dd className="mt-1 break-words">{text(payer.payer) || "Nguồn chưa cung cấp"}</dd></div>
      </dl>)}
      {!payers.length && <>
        {(ad.beneficiaries?.length || ad.beneficiary) && <p>Bên hưởng lợi · {ad.beneficiaries?.join(", ") || ad.beneficiary}</p>}
        {(ad.payers?.length || ad.payer) && <p>Bên thanh toán · {ad.payers?.join(", ") || ad.payer}</p>}
      </>}
      {ad.paid_for_by && <p>Bên tài trợ: {ad.paid_for_by}</p>}
      {info && <dl className="space-y-1">{Object.entries(info).filter(([, value]) => typeof value === "string" || typeof value === "number").map(([key, value]) => <div key={key} className="flex flex-wrap justify-between gap-2"><dt className="text-zinc-500">{key.replaceAll("_", " ")}</dt><dd className="break-words">{text(value)}</dd></div>)}</dl>}
    </section>
  );
}

export function AudienceDelivery({ ad }: { ad: LocalSearchAd }) {
  const [regionScope, setRegionScope] = useState(() => ad.regional_audience?.some((item) => item.scope === "EU") || !ad.regional_audience?.length ? "EU" : ad.regional_audience[0].scope);
  const [country, setCountry] = useState("");
  const [gender, setGender] = useState("");
  const [age, setAge] = useState("");
  const [sort, setSort] = useState<"asc" | "desc">("desc");
  const [page, setPage] = useState(0);
  const region = ad.regional_audience?.find((item) => item.scope === regionScope);
  const rows = useMemo(() => {
    // Never relabel EU cells as another region. Non-EU scopes only use their
    // own supplied breakdown; EU may fall back to the ad-level EU facts.
    const breakdown = region?.age_country_gender_reach_breakdown
      ?? (regionScope === "EU"
        ? ad.age_country_gender_reach_breakdown ?? ad.eu_demographic_breakdown
        : null);
    return deliveryRows({
      ...ad,
      age_country_gender_reach_breakdown: breakdown ?? [],
      eu_demographic_breakdown: null,
    });
  }, [ad, region, regionScope]);
  const countries = [...new Set(rows.map((row) => row.country))].sort();
  const ages = [...new Set(rows.map((row) => row.age))].sort();
  const filtered = rows.filter((row) => (!country || row.country === country) && (!gender || row.gender === gender) && (!age || row.age === age)).sort((a, b) => sort === "desc" ? b.reach - a.reach : a.reach - b.reach);
  const pages = Math.max(1, Math.ceil(filtered.length / 15));
  const currentPage = Math.min(page, pages - 1);
  const geographic = ad.regional_audience?.length
    ? ad.regional_audience.flatMap((item) => count(item.total_reach) ? [{ label: regionLabel(item.scope), value: item.total_reach }] : [])
    : sourceSeries(ad.total_reach_by_location);
  const directCountries = regionScope === "EU" ? sourceSeries(ad.eu_country_breakdown ?? ad.reach_by_country) : [];
  const countryChart = directCountries.length ? directCountries : countries.map((label) => ({ label, value: rows.filter((row) => row.country === label).reduce((sum, row) => sum + row.reach, 0) }));
  // Aggregate mutually exclusive age/gender cells only within one selected country.
  const chartCountry = country;
  const countryRows = rows.filter((row) => row.country === chartCountry);
  const ageChart = [...new Set(countryRows.map((row) => row.age))].map((label) => ({ label, value: countryRows.filter((row) => row.age === label).reduce((sum, row) => sum + row.reach, 0) }));
  const genderChart = [...new Set(countryRows.map((row) => row.gender))].map((label) => ({ label, value: countryRows.filter((row) => row.gender === label).reduce((sum, row) => sum + row.reach, 0) }));
  const reachProvider = ad.field_sources?.eu_total_reach ?? ad.provider;
  const history = (ad.reach_history ?? []).filter((point) => point.provider === reachProvider && point.scope === "EU");
  const grouped = (field: "age" | "gender") => [...new Set(rows.map((row) => row[field]).filter(Boolean))]
    .map((label) => ({ label, value: rows.filter((row) => row[field] === label).reduce((sum, row) => sum + row.reach, 0) }));
  // Aggregate only mutually exclusive supplied cells when no single country is selected.
  const aggregateAge = !country ? (sourceSeries(ad.reach_by_age).length ? sourceSeries(ad.reach_by_age) : grouped("age")) : [];
  const aggregateGender = !country ? (sourceSeries(ad.reach_by_gender).length ? sourceSeries(ad.reach_by_gender) : grouped("gender")) : [];
  const uk = ad.uk_total_reach ?? geographic.find((point) => point.label === "UK")?.value
    ?? sourceSeries(ad.total_reach_by_location).find((point) => point.label === "UK")?.value;
  if (ad.eu_total_reach == null && uk == null && ad.global_reach == null && !rows.length && !geographic.length && !countryChart.length && !aggregateAge.length && !aggregateGender.length && !ad.regional_audience?.length) return null;
  return (
    <section className="min-w-0 space-y-4 rounded-xl border border-zinc-200 bg-white p-5">
      <div><h2 className="text-sm font-semibold text-zinc-950">Audience Intelligence · Phân phối thực tế</h2><p className="mt-1 text-[11px] text-zinc-500">Reach do Meta ước tính từ nguồn; tách biệt targeting và số liệu ToolNet ước tính.</p></div>
      <dl className="grid grid-cols-2 gap-3 text-xs">
        <div className="rounded-lg bg-blue-50 p-3"><dt className="text-blue-800">EU Total Reach</dt><dd className="mt-1 text-xl font-semibold text-[#0866FF]">{ad.eu_total_reach == null ? "Chưa có dữ liệu" : formatNumeric(ad.eu_total_reach)}</dd></div>
        {uk != null && <div className="rounded-lg bg-blue-50 p-3"><dt className="text-blue-800">UK Total Reach</dt><dd className="mt-1 text-xl font-semibold">{formatNumeric(uk)}</dd></div>}
        {ad.global_reach != null && <div className="rounded-lg bg-zinc-50 p-3"><dt className="text-zinc-500">Global Reach do nguồn cung cấp</dt><dd className="mt-1 text-xl font-semibold">{formatNumeric(ad.global_reach)}</dd></div>}
      </dl>
      <p className="text-[11px] text-zinc-500">EU Reach chỉ phản ánh EU. Không cộng Reach các phiên bản và không suy ra Global Reach hoặc chi tiêu khi thiếu benchmark cùng phạm vi, thị trường và kỳ đo.</p>
      {!!ad.regional_audience?.length && <label className="flex flex-wrap items-center gap-2 text-xs text-zinc-600">Phạm vi bảng và biểu đồ nhân khẩu học<select value={regionScope} onChange={(event) => { setRegionScope(event.target.value); setCountry(""); setAge(""); setGender(""); setPage(0); }} className="rounded-md border border-zinc-200 p-2">{ad.regional_audience.map((item) => <option key={item.scope} value={item.scope}>{item.scope}{item.total_reach != null ? ` · Reach ${formatNumeric(item.total_reach)}` : ""}</option>)}</select></label>}
      {geographic.length > 0 && <ReachChart title="Reach theo phạm vi nguồn công bố" data={geographic} />}
      {rows.length > 0 && <>
        <div className="flex flex-wrap gap-2 text-xs">
          <select aria-label="Lọc quốc gia phân phối" value={country} onChange={(event) => { setCountry(event.target.value); setPage(0); }} className="max-w-full rounded-md border border-zinc-200 p-2"><option value="">Tất cả quốc gia</option>{countries.map((value) => <option key={value}>{value}</option>)}</select>
          <select aria-label="Lọc độ tuổi" value={age} onChange={(event) => { setAge(event.target.value); setPage(0); }} className="rounded-md border border-zinc-200 p-2"><option value="">Tất cả độ tuổi</option>{ages.map((value) => <option key={value}>{value}</option>)}</select>
          <select aria-label="Lọc giới tính" value={gender} onChange={(event) => { setGender(event.target.value); setPage(0); }} className="rounded-md border border-zinc-200 p-2"><option value="">Tất cả giới tính</option><option value="male">Nam</option><option value="female">Nữ</option><option value="unknown">Không rõ</option></select>
          <button type="button" onClick={() => setSort(sort === "desc" ? "asc" : "desc")} className="rounded-md border border-zinc-200 p-2">Reach {sort === "desc" ? "↓" : "↑"}</button>
        </div>
        <div className="max-w-full overflow-x-auto"><table className="w-full min-w-[500px] text-left text-xs"><thead><tr className="border-b border-zinc-200 text-zinc-500">{["Quốc gia", "Độ tuổi", "Giới tính", "Số người tiếp cận", "Tỷ lệ %"].map((title) => <th key={title} className="px-2 py-2 font-medium">{title}</th>)}</tr></thead><tbody>
          {filtered.slice(currentPage * 15, currentPage * 15 + 15).map((row, index) => {
            const denominator = regionScope === "EU" && ad.audience_delivery_scope === "EU" && ad.eu_country_breakdown
              ? sourceSeries(ad.eu_country_breakdown).find((item) => item.label === row.country)?.value : null;
            const percentage = denominator && row.reach <= denominator ? `${(row.reach / denominator * 100).toFixed(1)}%` : "—";
            return <tr key={`${row.country}-${row.age}-${row.gender}-${index}`} className="border-b border-zinc-100"><td className="px-2 py-2">{row.country || "Không rõ"}</td><td className="px-2">{row.age || "Không rõ"}</td><td className="px-2">{row.gender}</td><td className="px-2 tabular-nums">{formatNumeric(row.reach)}</td><td className="px-2" title="Tỷ lệ trên Reach cùng quốc gia do nguồn công bố">{percentage}</td></tr>;
          })}
        </tbody></table></div>
        <div className="flex items-center justify-between text-xs text-zinc-500"><span>{filtered.length} hàng · Trang {currentPage + 1}/{pages}</span><div className="flex gap-3"><button disabled={currentPage === 0} onClick={() => setPage(currentPage - 1)} className="disabled:opacity-30">Trước</button><button disabled={currentPage + 1 >= pages} onClick={() => setPage(currentPage + 1)} className="disabled:opacity-30">Sau</button></div></div>
      </>}
      {!rows.length && <p className="text-xs text-zinc-500">Nguồn chưa cung cấp bảng Reach theo tổ hợp quốc gia, độ tuổi và giới tính.</p>}
      <div className="grid min-w-0 gap-3 xl:grid-cols-3">
        <ReachChart title="Reach theo quốc gia" data={countryChart} note={directCountries.length ? "Số liệu theo quốc gia từ nguồn." : "Tổng các ô nhân khẩu học từng quốc gia; không cộng thành tổng Reach EU."} />
        <ReachChart title="Reach theo độ tuổi" data={aggregateAge} note={!sourceSeries(ad.reach_by_age).length && aggregateAge.length ? "Tổng các ô độ tuổi do nguồn công bố; không thay thế Reach tổng." : undefined} />
        <ReachChart title="Reach theo giới tính" data={aggregateGender} note={!sourceSeries(ad.reach_by_gender).length && aggregateGender.length ? "Tổng các ô giới tính do nguồn công bố; không thay thế Reach tổng." : undefined} />
        {!!countryRows.length && <ReachChart title={`Nhóm tuổi · ${chartCountry}`} data={ageChart} />}
        {!!countryRows.length && <ReachChart title={`Giới tính · ${chartCountry}`} data={genderChart} />}
      </div>
      {country && ad.target_locations?.length ? <p className="text-xs text-zinc-600">Quốc gia đang xem: {country}. Đối chiếu với danh sách targeting ở trên; không xuất hiện trong một lần phân phối chưa chứng minh quốc gia bị loại trừ.</p> : null}
      {history.length >= 2 && <ReachChart title="Lịch sử EU Reach · các lần quan sát thực tế" data={history.map((point) => ({ label: new Date(point.observed_at).toLocaleDateString("vi-VN"), value: point.reach }))} note="Chỉ hiển thị cùng nguồn và cùng phạm vi EU. Không cộng Reach giữa các lần tracking." />}
    </section>
  );
}
