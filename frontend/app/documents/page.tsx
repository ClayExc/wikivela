import type { Metadata } from "next";
import { DocumentManager } from "@/components/document-manager";

export const metadata: Metadata = {
  title: "文档管理",
};

export default function DocumentsPage() {
  return <DocumentManager />;
}
