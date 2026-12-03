import { AssetBrowser } from "../components/AssetBrowser";
import { PageHead } from "../components/common";

export default function Library() {
  return (
    <div className="page">
      <PageHead title="Asset Library" sub="Every downloaded and processed image, searchable and exportable." />
      <AssetBrowser />
    </div>
  );
}
