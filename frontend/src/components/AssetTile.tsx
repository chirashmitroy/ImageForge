import type { Asset } from "../types";
import { bytes, dims } from "../services/format";
import { ProcessingBadge } from "./common";

interface Props {
  asset: Asset;
  selected?: boolean;
  onToggle?: (a: Asset) => void;
  onOpen?: (a: Asset) => void;
  showProcessed?: boolean;
  compact?: boolean;
}

export function AssetTile({ asset, selected, onToggle, onOpen, showProcessed = true, compact }: Props) {
  const processed = showProcessed && asset.processed_thumb_url;
  return (
    <div className={`tile ${selected ? "selected" : ""}`} onClick={() => onOpen?.(asset)} role="button" tabIndex={0}
      onKeyDown={(e) => { if (e.key === "Enter") onOpen?.(asset); }}>
      {onToggle && (
        <label className="pick" onClick={(e) => e.stopPropagation()}>
          <input type="checkbox" checked={Boolean(selected)} onChange={() => onToggle(asset)} aria-label={`Select ${asset.name}`} />
        </label>
      )}
      <div className="corner"><ProcessingBadge status={asset.processing_status} /></div>
      <div className={`thumb ${processed ? "checker" : ""}`}>
        <img src={processed ? asset.processed_thumb_url! : asset.thumb_url} alt={asset.name} loading="lazy" />
      </div>
      {!compact && (
        <div className="meta">
          <div className="name ellipsis" title={asset.name}>{asset.name}</div>
          <div className="small muted">{dims(asset.width, asset.height)} · {(asset.file_format ?? "").toUpperCase()} · {bytes(asset.file_size)}</div>
        </div>
      )}
    </div>
  );
}
