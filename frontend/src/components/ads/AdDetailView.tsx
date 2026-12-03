"use client";

import { AdDetailSimulation } from "./AdDetailSimulation";
import { useEffect, useState } from "react";
import { useParams, useSearchParams } from "next/navigation";
import { customerApi } from "@/lib/api";
import { ApiClientError } from "@/lib/api";
import { safeExternalHref } from "@/lib/format";
import {
  AdDetailErrorState,
  AdDetailLoadingState,
  AdDetailEnrichNote,
  AdDetailHeader,
  AdDetailCreativeMediaGallery,
  AdDetailKpiBentoTiles,
  AdDetailEstimateDetailPanel,
  AdDetailHistoryCard,
  AdDetailRelatedAdsSection,
  AdDetailCampaignPlanCta,
} from "@/components/ads";
import { CreativeVariants } from "./CreativeVariants";
import { AdSourceFacts } from "./AdSourceFacts";
import { AudienceTargeting, AdvertiserTransparency, AudienceDelivery } from "@/components/ads/AudienceIntelligence";
import type {
  AdDownloadCapabilities,
  AdvertisementHistory,
  LocalSearchAd,
  RelatedAdsPage,
} from "@/types/api";

type DetailErrorAction = "login" | "retry";

interface DetailErrorState {
  title: string;
  description: string;
  code?: string;
  action: DetailErrorAction;
}

function describeDetailError(error: unknown): DetailErrorState {
  if (!(error instanceof ApiClientError)) {
    return {
      title: "Không thể tải chi tiết quảng cáo",
      description: "Đã xảy ra lỗi không xác định. Vui lòng thử lại.",
      action: "retry",
    };
  }

  if (error.kind === "session" || error.status === 401) {
    return {
      title: "Phiên đăng nhập đã hết hạn",
      description: "Vui lòng đăng nhập lại để xem chi tiết quảng cáo này.",
      code: error.code,
      action: "login",
    };
  }

  if (error.kind === "timeout" || error.code === "REQUEST_TIMEOUT") {
    return {
      title: "Hết thời gian kết nối",
      description:
        "Máy chủ phản hồi quá lâu. Kết nối có thể chậm hoặc tác vụ bổ sung dữ liệu đang mất nhiều thời gian.",
      code: error.code,
      action: "retry",
    };
  }

  if (error.kind === "network") {
    return {
      title: "Không thể kết nối dịch vụ",
      description: "Kết nối mạng bị gián đoạn. Vui lòng kiểm tra mạng và thử lại.",
      code: error.code,
      action: "retry",
    };
  }

  if (error.status === 403) {
    return {
      title: "Không có quyền xem quảng cáo",
      description:
        "Tài khoản hiện tại không được phép truy cập quảng cáo này. Liên hệ quản trị viên workspace nếu cần cấp quyền.",
      code: error.code,
      action: "retry",
    };
  }

  if (error.status === 404) {
    return {
      title: "Quảng cáo không tồn tại",
      description:
        "Không tìm thấy quảng cáo có mã này. Kiểm tra lại đường dẫn hoặc quay về thư viện.",
      code: error.code,
      action: "retry",
    };
  }

  if (error.status === 429) {
    return {
      title: "Đã hết hạn mức sử dụng",
      description:
        "Workspace đã dùng hết hạn mức hiện tại. Vui lòng thử lại sau hoặc nâng cấp gói dịch vụ.",
      code: error.code,
      action: "retry",
    };
  }

  if (error.status >= 500) {
    return {
      title: "Dịch vụ tạm thời không khả dụng",
      description:
        "Máy chủ đang gặp sự cố tạm thời. Dữ liệu quảng cáo chưa bị coi là không tồn tại.",
      code: error.code,
      action: "retry",
    };
  }

  return {
    title: "Không thể tải chi tiết quảng cáo",
    description: error.message,
    code: error.code,
    action: "retry",
  };
}

export function AdDetailView() {
  const params = useParams<{ libraryId: string }>();
  const searchParams = useSearchParams();
  const libraryId = decodeURIComponent(params.libraryId);
  const platform = searchParams.get("platform") ?? "meta";

  const [ad, setAd] = useState<LocalSearchAd | null>(null);
  const [caps, setCaps] = useState<AdDownloadCapabilities | null>(null);
  const [history, setHistory] = useState<AdvertisementHistory | null>(null);
  const [relatedMode, setRelatedMode] = useState<"fanpage" | "domain" | "creative_group">("fanpage");
  const [relatedAds, setRelatedAds] = useState<RelatedAdsPage["items"]>([]);
  const [relatedBusy, setRelatedBusy] = useState(false);
  const [relatedNote, setRelatedNote] = useState<string | null>(null);
  const [relatedReloadKey, setRelatedReloadKey] = useState(0);
  const [historyWindow, setHistoryWindow] = useState<"5d" | "7d" | "14d" | "30d">("30d");
  const [chartMetric, setChartMetric] = useState<"impressions" | "creatives">("impressions");
  const [selectedCreativeIdx, setSelectedCreativeIdx] = useState(0);
  const [loading, setLoading] = useState(true);
  const [detailError, setDetailError] = useState<DetailErrorState | null>(null);
  const [retryNonce, setRetryNonce] = useState(0);
  const [dlMessage, setDlMessage] = useState<string | null>(null);
  const [enrichBusy, setEnrichBusy] = useState(false);
  const [enrichNote, setEnrichNote] = useState<string | null>(null);
  const [savedNotice, setSavedNotice] = useState(false);
  const detailReady = ad !== null && ad.library_id === libraryId;

  useEffect(() => {
    let active = true;
    async function load() {
      setLoading(true);
      setDetailError(null);
      try {
        const detail = await customerApi.getAdDetail(libraryId, platform);
        if (!active) return;
        setAd(detail);
        setLoading(false);
        const capRes = await customerApi
          .inspectAdDownloads(detail.library_id, detail.platform)
          .catch(() => null);
        if (active) setCaps(capRes);

        if (detail.advertisement_id) {
          const histRes = await customerApi
            .getAdHistory(detail.advertisement_id, historyWindow)
            .catch(() => null);
          if (active) setHistory(histRes);
        }
      } catch (err) {
        if (!active) return;
        setDetailError(describeDetailError(err));
      } finally {
        if (active) setLoading(false);
      }
    }
    void load();
    return () => {
      active = false;
    };
  }, [libraryId, platform, historyWindow, retryNonce]);

  useEffect(() => {
    if (!ad) return;
    let active = true;
    async function loadRelated() {
      if (!ad) return;
      setRelatedNote(null);
      if (relatedMode === "fanpage" && !ad.page_id) {
        setRelatedAds([]);
        setRelatedNote("Quảng cáo chưa có Page ID để tìm cùng Fanpage.");
        return;
      }
      if (relatedMode === "domain" && !ad.verified_domains.length) {
        setRelatedAds([]);
        setRelatedNote("Chưa có landing domain đã xác minh để tìm quảng cáo cùng Domain.");
        return;
      }
      if (relatedMode === "creative_group" && !ad.creative_group_id) {
        setRelatedAds([]);
        setRelatedNote("Chưa có nhóm creative đã được so sánh.");
        return;
      }
      try {
        const res = await customerApi.getRelatedAds({
          by: relatedMode,
          page_id: relatedMode === "fanpage" ? ad.page_id : undefined,
          domain: relatedMode === "domain" ? ad.verified_domains[0] : undefined,
          creative_group_id:
            relatedMode === "creative_group" ? ad.creative_group_id : undefined,
          exclude_advertisement_id: ad.advertisement_id ?? undefined,
        });
        if (active) setRelatedAds(res.items);
      } catch {
        if (active) setRelatedAds([]);
      }
    }
    void loadRelated();
    return () => {
      active = false;
    };
  }, [ad, relatedMode, relatedReloadKey]);

  useEffect(() => {
    if (!detailReady) return;
    let active = true;
    setEnrichBusy(true);
    void customerApi.enrichAdDetail(libraryId, platform, "auto").then((response) => {
      if (!active) return;
      setAd(response.ad);
      setEnrichNote(response.message);
    }).catch(() => {
      if (active) setEnrichNote("Chưa thể bổ sung chi tiết. Đang hiển thị dữ liệu đã lưu.");
    }).finally(() => {
      if (active) setEnrichBusy(false);
    });
    return () => { active = false; };
  }, [libraryId, platform, detailReady]);

  const handleEnrichFromGateway = async () => {
    if (!ad || enrichBusy) return;
    setEnrichBusy(true);
    setEnrichNote("Đang cập nhật chi tiết quảng cáo…");
    try {
      const res = await customerApi.enrichAdDetail(ad.library_id, ad.platform, "auto");
      setAd(res.ad);
      setRelatedReloadKey((value) => value + 1);
      setEnrichNote(res.message);
      const capRes = await customerApi
        .inspectAdDownloads(res.ad.library_id, res.ad.platform)
        .catch(() => null);
      if (capRes) setCaps(capRes);
    } catch (err) {
      setEnrichNote(
        err instanceof ApiClientError ? err.message : "Chưa thể cập nhật quảng cáo.",
      );
    } finally {
      setEnrichBusy(false);
    }
  };

  const loadRelatedFromGateway = async () => {
    if (!ad || relatedBusy) return;
    const filters =
      relatedMode === "fanpage" && ad.page_id
        ? { page_id: ad.page_id }
        : relatedMode === "domain" && ad.verified_domains[0]
          ? { domain: ad.verified_domains[0] }
          : ad.page_id
            ? { page_id: ad.page_id }
            : ad.verified_domains[0]
              ? { domain: ad.verified_domains[0] }
              : null;
    if (!filters) {
      setRelatedNote("Chưa có Page ID hoặc domain để tải thêm dữ liệu.");
      return;
    }
    setRelatedBusy(true);
    setRelatedNote("Đang tải quảng cáo liên quan…");
    try {
      const response = await customerApi.searchAds({
        keyword: null,
        filters,
        page_size: 25,
      });
      setRelatedNote(
        response.upstream_attempted
          ? "Đã cập nhật quảng cáo liên quan."
          : "Đang hiển thị quảng cáo hiện có.",
      );
      setRelatedReloadKey((value) => value + 1);
    } catch (err) {
      setRelatedNote(
        err instanceof ApiClientError
          ? err.message
          : "Không thể tải thêm quảng cáo liên quan.",
      );
    } finally {
      setRelatedBusy(false);
    }
  };

  const triggerDownload = async (assetKind: "video" | "image" | "thumbnail", idx: number) => {
    if (!ad) return;
    setDlMessage("Đang xác thực quyền tải...");
    try {
      const res = await customerApi.resolveAdDownload({
        platform: ad.platform,
        library_id: ad.library_id,
        request: {
          source_surface: "ad_detail",
          delivery_method: "DIRECT_CDN_DOWNLOAD",
          asset_kind: assetKind,
          creative_index: idx,
          include_thumbnail_fallback: assetKind === "video",
        },
      });
      const safe = safeExternalHref(res.target_url);
      if (!safe) {
        setDlMessage("URL CDN không hợp lệ.");
        return;
      }
      const a = document.createElement("a");
      a.href = safe;
      a.download = res.safe_filename;
      a.target = "_blank";
      a.rel = "noopener noreferrer";
      document.body.appendChild(a);
      a.click();
      document.body.removeChild(a);
      await customerApi.reportDownloadComplete(res.request_id).catch(() => null);
      setDlMessage(`Đã bắt đầu tải ${res.safe_filename}`);
    } catch (err) {
      setDlMessage(err instanceof ApiClientError ? err.message : "Không thể tải media.");
    }
  };

  const handleSaveFavorite = async () => {
    if (!ad) return;
    await customerApi
      .saveFavorite({
        platform: ad.platform,
        library_id: ad.library_id,
        advertisement_id: ad.advertisement_id ?? undefined,
      })
      .then(() => setSavedNotice(true));
  };

  if (loading) {
    return <AdDetailLoadingState />;
  }

  if (detailError || !ad) {
    const resolvedError =
      detailError ??
      ({
        title: "Không thể tải chi tiết quảng cáo",
        description: "Dữ liệu quảng cáo chưa sẵn sàng. Vui lòng thử lại.",
        action: "retry",
      } satisfies DetailErrorState);

    return (
      <AdDetailErrorState
        error={resolvedError}
        onRetry={() => setRetryNonce((value) => value + 1)}
      />
    );
  }

  const unverifiedPage = ad.platform === "meta" && !!ad.page_id && !/^\d+$/.test(ad.page_id);
  return (
    <div className="space-y-5">
      <AdDetailHeader
        ad={ad}
        enrichBusy={enrichBusy}
        savedNotice={savedNotice}
        selectedCreativeIdx={selectedCreativeIdx}
        onEnrichFromGateway={handleEnrichFromGateway}
        onSaveFavorite={handleSaveFavorite}
        onDownloadMedia={triggerDownload}
      />

      <AdDetailEnrichNote enrichNote={enrichNote} />

      <div className="grid gap-5 lg:grid-cols-12">
        <div className="min-w-0 space-y-4 lg:col-span-5">
          <CreativeVariants ad={ad} onDownload={triggerDownload} />
          <AdDetailCreativeMediaGallery
            ad={ad}
            selectedCreativeIdx={selectedCreativeIdx}
            onSelectCreative={setSelectedCreativeIdx}
            onDownloadMedia={triggerDownload}
            onCopyLibraryId={() => {
              navigator.clipboard.writeText(ad?.library_id ?? "");
            }}
            dlMessage={dlMessage}
            capsUnavailableReasons={caps?.unavailable_reasons ?? []}
          />
        </div>

        <div className="min-w-0 space-y-4 lg:col-span-7">
          {unverifiedPage ? <p className="rounded-lg border border-zinc-200 p-4 text-sm">Chưa xác minh được Fanpage của quảng cáo này. Thông tin đối tượng và số liệu phân phối đang chờ xác minh.</p> : <>
            <AdSourceFacts ad={ad} />
            <AudienceTargeting ad={ad} />
            <AdvertiserTransparency ad={ad} />
          </>}

          <details className="rounded-xl border border-zinc-200 bg-white p-5" open>
            <summary className="cursor-pointer text-sm font-semibold">Hiệu quả và ước tính</summary>
            <AdDetailKpiBentoTiles ad={ad} />
            <AdDetailEstimateDetailPanel ad={ad} initiallyOpen={false} />
            <AdDetailSimulation key={ad.library_id} ad={ad}/>
          </details>

          {(history?.snapshots.length ?? 0) >= 2 && <AdDetailHistoryCard
            history={history}
            historyWindow={historyWindow}
            chartMetric={chartMetric}
            onChangeHistoryWindow={setHistoryWindow}
            onChangeChartMetric={setChartMetric}
            isLoading={false}
          />}

          {(history?.snapshots.length ?? 0) < 2 && <p className="text-sm text-zinc-600">Lịch sử tăng trưởng đang tích lũy dữ liệu quan sát.</p>}
          <AdDetailRelatedAdsSection
            relatedAds={relatedAds}
            relatedMode={relatedMode}
            relatedNote={relatedNote}
            relatedBusy={relatedBusy}
            onChangeRelatedMode={setRelatedMode}
            onLoadRelatedFromGateway={loadRelatedFromGateway}
          />

          <AdDetailCampaignPlanCta ad={ad} />
        </div>
      </div>

      {!unverifiedPage && <AudienceDelivery ad={ad} />}
    </div>
  );
}