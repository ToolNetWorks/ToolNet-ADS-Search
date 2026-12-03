import type { LocalSearchAd } from "@/types/api";
import { safeExternalHref } from "@/lib/format";

const groups = [
  ["Thông tin quảng cáo", [
    ["page_likes", "Lượt thích trang"], ["page_categories", "Danh mục trang"], ["description", "Mô tả"],
    ["domain", "Tên miền"], ["countries", "Các quốc gia được nguồn ghi nhận"], ["languages", "Ngôn ngữ"],
    ["display_format", "Định dạng"], ["categories", "Danh mục"], ["gated_type", "Giới hạn hiển thị"],
    ["creation_time", "Thời điểm tạo"], ["active_duration_seconds", "Thời gian hoạt động (giây)"],
    ["creative_count", "Số nội dung sáng tạo"], ["collation_count", "Số quảng cáo trong nhóm"], ["collation_id", "Mã nhóm"],
  ]],
  ["Số liệu do nguồn cung cấp", [
    ["spend", "Chi tiêu"], ["currency", "Tiền tệ"], ["spend_text", "Khoảng chi tiêu công bố"],
    ["impressions", "Lượt hiển thị"], ["impressions_text", "Khoảng hiển thị công bố"],
    ["estimated_audience_size", "Quy mô đối tượng tiềm năng"], ["estimated_audience_size_text", "Khoảng quy mô đối tượng"],
    ["total_reach", "Số người tiếp cận theo nguồn"], ["frequency", "Tần suất"], ["clicks", "Lượt nhấp"],
    ["ctr", "Tỷ lệ nhấp theo nguồn"], ["cpm", "Chi phí mỗi nghìn lượt hiển thị"], ["cpc", "Chi phí mỗi lượt nhấp"],
    ["video_views", "Lượt xem video"], ["engagement", "Tương tác"],
  ]],
  ["Nội dung và liên kết khác", [
    ["creative_titles", "Tiêu đề"], ["creative_bodies", "Nội dung"], ["creative_descriptions", "Mô tả"],
    ["creative_captions", "Chú thích"], ["extra_texts", "Văn bản khác"], ["extra_links", "Liên kết khác"],
    ["ad_library_url", "Thư viện quảng cáo"], ["snapshot_url", "Bản xem quảng cáo"],
    ["images", "Hình ảnh"], ["videos", "Video"], ["thumbnails", "Ảnh thu nhỏ"],
  ]],
  ["Thông tin phân phối và minh bạch khác", [
    ["delivery_by_region", "Phân phối theo khu vực"], ["demographic_distribution", "Tỷ lệ nhân khẩu học"],
    ["branded_content", "Nội dung thương hiệu"], ["regional_regulation_data", "Công bố theo khu vực"],
  ]],
] as const satisfies ReadonlyArray<readonly [string, ReadonlyArray<readonly [keyof LocalSearchAd, string]>]>;

function available(value: unknown): boolean {
  if (value == null || value === "") return false;
  if (typeof value === "object") return Object.values(value).some(available);
  return true;
}

function Fact({ value }: { value: unknown }) {
  if (typeof value === "boolean") return <>{value ? "Có" : "Không"}</>;
  if (typeof value === "number") return <>{value.toLocaleString("vi-VN")}</>;
  if (typeof value === "string") {
    const url = value.startsWith("https://") && safeExternalHref(value);
    return url ? <a href={url} target="_blank" rel="noopener noreferrer" className="break-all text-blue-700">{value}</a> : <>{value}</>;
  }
  if (!value || typeof value !== "object") return null;
  if ("lower" in value || "upper" in value) {
    const lo = "lower" in value ? value.lower : null;
    const hi = "upper" in value ? value.upper : null;
    if (lo == null) return <>Tối đa <Fact value={hi}/></>;
    if (hi == null) return <>Từ <Fact value={lo}/></>;
    return <><Fact value={lo}/> – <Fact value={hi}/></>;
  }
  if (Array.isArray(value)) return <ul>{value.filter(available).map((item, i) => <li key={i}><Fact value={item}/></li>)}</ul>;
  return <dl>{Object.entries(value).filter(([, item]) => available(item)).map(([key, item]) => <div key={key}><dt className="inline text-zinc-500">{key.replaceAll("_", " ")} · </dt><dd className="inline"><Fact value={item}/></dd></div>)}</dl>;
}

export function AdSourceFacts({ ad }: { ad: LocalSearchAd }) {
  return <>{groups.map(([title, fields]) => {
    const supplied = fields.filter(([key]) => available(ad[key]));
    if (!supplied.length) return null;
    return <details key={title} className="rounded-xl border border-zinc-200 bg-white p-4" open={title === "Thông tin quảng cáo"}>
      <summary className="cursor-pointer text-sm font-semibold">{title}</summary>
      <dl className="mt-3 divide-y divide-zinc-100 text-xs">{supplied.map(([key, label]) => <div key={key} className="grid grid-cols-[minmax(7rem,1fr)_2fr] gap-3 py-2">
        <dt className="text-zinc-600">{label}</dt><dd className="min-w-0 break-words"><Fact value={ad[key]}/></dd>
      </div>)}</dl>
    </details>;
  })}</>;
}
