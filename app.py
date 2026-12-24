"""Local Streamlit Web UI for Facebook rental screenshot extraction and review."""

from __future__ import annotations

import json
import os
import platform
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Optional

import streamlit as st

from core.config import DEFAULT_MODEL_CHAIN, PROJECT_ROOT, get_api_key, is_paid_fallback_enabled
from core.db import ListingDB
from core.extractor import GeminiExtractor
from core.pipeline import IngestItemResult, collect_image_paths, process_images
from core.schema import PropertyType, RecordStatus

st.set_page_config(
    page_title="Rental Screenshot Analyzer",
    page_icon="🏠",
    layout="wide",
)


def _resolve_image_path(rel_or_abs: str) -> Path:
    p = Path(rel_or_abs)
    if p.is_absolute():
        return p
    return (PROJECT_ROOT / p).resolve()


def _open_in_os_viewer(file_path: Path, reveal: bool = False) -> Optional[str]:
    if not file_path.exists():
        return f"Image file not found: {file_path}"
    system = platform.system()
    try:
        if system == "Darwin":
            cmd = ["open", "-R", str(file_path)] if reveal else ["open", str(file_path)]
            subprocess.Popen(cmd)
        elif system == "Windows":
            if reveal:
                subprocess.Popen(["explorer", "/select,", str(file_path)])
            else:
                os.startfile(str(file_path))  # type: ignore[attr-defined]
        else:
            target = str(file_path.parent if reveal else file_path)
            subprocess.Popen(["xdg-open", target])
        return None
    except Exception as exc:
        return f"Failed to open file: {exc}"


def _format_vnd(value: Optional[int]) -> str:
    if value is None:
        return "—"
    return f"{value:,} VND"


def _render_sidebar(db: ListingDB) -> dict[str, Any]:
    st.sidebar.title("Filters & Settings")

    stats = db.get_stats()
    st.sidebar.caption(
        f"Database: {stats['total']} total · {stats['needs_review']} needs review"
    )

    keyword = st.sidebar.text_input(
        "Keyword Search",
        placeholder="Address, phone, poster, group, specs...",
    )

    status_options = ["ALL", RecordStatus.NEEDS_REVIEW.value, RecordStatus.OK.value, RecordStatus.REVIEWED.value]
    status_filter = st.sidebar.selectbox("Status", status_options, index=0)

    all_types = [t.value for t in PropertyType]
    selected_types = st.sidebar.multiselect(
        "Property Type",
        options=all_types,
        default=[],
        placeholder="All types",
    )

    col_min, col_max = st.sidebar.columns(2)
    min_mil = col_min.number_input("Min Rent (M VND)", min_value=0.0, value=0.0, step=0.5)
    max_mil = col_max.number_input("Max Rent (M VND)", min_value=0.0, value=0.0, step=1.0, help="0 = no upper limit")
    include_missing_price = st.sidebar.checkbox("Include listings without price", value=True)

    st.sidebar.divider()
    st.sidebar.subheader("Gemini AI Settings")

    env_key = get_api_key()
    if env_key:
        st.sidebar.success("GEMINI_API_KEY detected")
        session_api_key = env_key
    else:
        session_api_key = st.sidebar.text_input(
            "GEMINI_API_KEY",
            type="password",
            help="Set in .env or paste here for this session.",
        )

    selected_model = st.sidebar.selectbox(
        "Primary Model (Free Tier)",
        options=DEFAULT_MODEL_CHAIN,
        index=0,
    )
    allow_paid_fallback = st.sidebar.checkbox(
        "Allow Paid Fallback",
        value=is_paid_fallback_enabled(),
        help="Only used if ALL free-tier models fail or exhaust quota.",
    )

    return {
        "keyword": keyword,
        "status": status_filter,
        "property_types": selected_types,
        "min_price_vnd": int(min_mil * 1_000_000) if min_mil > 0 else None,
        "max_price_vnd": int(max_mil * 1_000_000) if max_mil > 0 else None,
        "include_missing_price": include_missing_price,
        "api_key": session_api_key or None,
        "primary_model": selected_model,
        "allow_paid_fallback": allow_paid_fallback,
    }


def _render_explorer_tab(db: ListingDB, filters: dict[str, Any]) -> None:
    stats = db.get_stats()
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Total Listings", stats["total"])
    m2.metric("Needs Review", stats["needs_review"])
    m3.metric("With Phone Number", stats["with_phone"])
    m4.metric("Average Monthly Rent", _format_vnd(stats["avg_price"]))

    rows = db.query_listings(
        keyword=filters["keyword"],
        status=filters["status"],
        property_types=filters["property_types"] or None,
        min_price_vnd=filters["min_price_vnd"],
        max_price_vnd=filters["max_price_vnd"],
        include_missing_price=filters["include_missing_price"],
    )

    if not rows:
        st.info("No listings match the current filters. Import screenshots in the 'Import Screenshots' tab or via CLI.")
        return

    table_data = [
        {
            "ID": r["id"],
            "Status": r["status"],
            "Type": r["property_type"],
            "Monthly Rent (VND)": r["price_vnd_month"],
            "Price Notes": r["price_text"] or "",
            "Phone": r["phone"] or "",
            "Address": r["address_raw"] or "",
            "Poster": r["poster_name"] or "",
            "Group": r["group_name"] or "",
            "Review Reason": r["review_reason"] or "",
        }
        for r in rows
    ]

    event = st.dataframe(
        table_data,
        width="stretch",
        hide_index=True,
        on_select="rerun",
        selection_mode="single-row",
    )

    selected_indices = event.selection.rows if event and event.selection else []
    if selected_indices:
        selected_row = rows[selected_indices[0]]
    else:
        row_labels = {
            r["id"]: f"#{r['id']} | {r['status']} | {r['address_raw'] or r['original_filename'] or 'Untitled'}"
            for r in rows
        }
        chosen_id = st.selectbox(
            "Select a listing to inspect or edit",
            options=[r["id"] for r in rows],
            format_func=lambda rid: row_labels[rid],
        )
        selected_row = next(r for r in rows if r["id"] == chosen_id)

    st.divider()
    left_col, right_col = st.columns([1.05, 1.15], gap="large")

    with left_col:
        st.subheader(f"Screenshot Preview (#{selected_row['id']})")
        abs_img = _resolve_image_path(selected_row["image_path"])
        if abs_img.exists():
            st.image(str(abs_img), width="stretch")
        else:
            st.warning(f"Image file missing on disk: {abs_img}")

        btn1, btn2 = st.columns(2)
        if btn1.button("Open in Preview", width="stretch"):
            err = _open_in_os_viewer(abs_img, reveal=False)
            if err:
                st.error(err)
        if btn2.button("Reveal in Finder", width="stretch"):
            err = _open_in_os_viewer(abs_img, reveal=True)
            if err:
                st.error(err)

        st.caption(
            f"File: {selected_row.get('original_filename') or 'N/A'} · "
            f"Model: {selected_row.get('model_used')} · "
            f"Hash: {selected_row['file_hash'][:12]}..."
        )

    with right_col:
        st.subheader("Listing Details & Quick Edit")
        if selected_row.get("review_reason"):
            st.warning(f"Review Flags: {selected_row['review_reason']}")

        with st.form(key=f"edit_form_{selected_row['id']}"):
            c1, c2 = st.columns(2)
            poster_name = c1.text_input("Poster Name", value=selected_row.get("poster_name") or "")
            group_name = c2.text_input("Facebook Group", value=selected_row.get("group_name") or "")

            c3, c4 = st.columns(2)
            phone = c3.text_input("Normalized Phone", value=selected_row.get("phone") or "")
            phone_raw = c4.text_input("Raw Contact Text", value=selected_row.get("phone_raw") or "")

            address_raw = st.text_input("Address (Verbatim)", value=selected_row.get("address_raw") or "")

            type_values = [t.value for t in PropertyType]
            cur_type = selected_row.get("property_type") or PropertyType.OTHER.value
            type_idx = type_values.index(cur_type) if cur_type in type_values else 0

            status_values = [s.value for s in RecordStatus]
            cur_status = selected_row.get("status") or RecordStatus.OK.value
            status_idx = status_values.index(cur_status) if cur_status in status_values else 0

            c5, c6 = st.columns(2)
            property_type = c5.selectbox("Property Type", type_values, index=type_idx)
            status_val = c6.selectbox("Status", status_values, index=status_idx)

            c7, c8 = st.columns(2)
            price_min = c7.number_input(
                "Monthly Rent Min (VND)",
                min_value=0,
                step=500_000,
                value=int(selected_row["price_vnd_month"] or 0),
                help="Set 0 to store NULL (missing price).",
            )
            price_max = c8.number_input(
                "Monthly Rent Max (VND)",
                min_value=0,
                step=500_000,
                value=int(selected_row["price_vnd_max"] or 0),
                help="Set 0 if single price or unknown.",
            )

            price_text = st.text_input("Price Notes (Original)", value=selected_row.get("price_text") or "")
            specs_summary = st.text_area("Specs Summary", value=selected_row.get("specs_summary") or "", height=90)

            save_col, review_col = st.columns(2)
            save_clicked = save_col.form_submit_button("Save Changes", width="stretch")
            mark_reviewed_clicked = review_col.form_submit_button(
                "Save & Mark Reviewed",
                type="primary",
                width="stretch",
            )

            if save_clicked or mark_reviewed_clicked:
                final_status = RecordStatus.REVIEWED.value if mark_reviewed_clicked else status_val
                db.update_listing(
                    selected_row["id"],
                    {
                        "poster_name": poster_name.strip() or None,
                        "group_name": group_name.strip() or None,
                        "phone": phone.strip() or None,
                        "phone_raw": phone_raw.strip() or None,
                        "address_raw": address_raw.strip() or None,
                        "property_type": property_type,
                        "price_vnd_month": price_min if price_min > 0 else None,
                        "price_vnd_max": price_max if price_max > 0 else None,
                        "price_text": price_text.strip() or None,
                        "specs_summary": specs_summary.strip() or None,
                        "status": final_status,
                        "review_reason": None if mark_reviewed_clicked else selected_row.get("review_reason"),
                    },
                )
                st.success("Listing updated.")
                st.rerun()

        if st.button("Delete Listing", type="secondary"):
            db.delete_listing(selected_row["id"])
            st.success(f"Deleted listing #{selected_row['id']}.")
            st.rerun()

        with st.expander("View Raw AI JSON"):
            try:
                parsed_json = json.loads(selected_row["raw_json"])
                st.json(parsed_json)
            except Exception:
                st.code(selected_row["raw_json"])


def _run_batch_with_progress(
    image_paths: list[Path],
    db: ListingDB,
    api_key: str,
    primary_model: str,
    reprocess: bool,
    allow_paid_fallback: bool = False,
) -> None:
    extractor = GeminiExtractor(
        api_key=api_key,
        primary_model=primary_model,
        allow_paid_fallback=allow_paid_fallback,
    )
    progress_bar = st.progress(0, text="Starting batch extraction...")
    log_lines: list[str] = []
    log_box = st.empty()

    def on_progress(idx: int, total: int, item: IngestItemResult) -> None:
        progress_bar.progress(idx / total, text=f"Processing {idx}/{total}: {item.source_path.name}")
        if item.status == "SKIPPED_DUPLICATE":
            log_lines.append(f"- **SKIP** (duplicate): `{item.source_path.name}`")
        elif item.status == "ERROR":
            log_lines.append(f"- **ERROR**: `{item.source_path.name}` -> {item.error}")
        else:
            rec = item.record or {}
            log_lines.append(
                f"- **IMPORTED** (`{rec.get('model_used')}`): `{item.source_path.name}` | "
                f"Status: `{rec.get('status')}` | Price: `{_format_vnd(rec.get('price_vnd_month'))}` | "
                f"Phone: `{rec.get('phone') or 'N/A'}`"
            )
        log_box.markdown("\n".join(log_lines[-15:]))

    results = process_images(
        image_paths=image_paths,
        db=db,
        extractor=extractor,
        reprocess=reprocess,
        progress_callback=on_progress,
    )
    imported = sum(1 for r in results if r.status == "IMPORTED")
    skipped = sum(1 for r in results if r.status == "SKIPPED_DUPLICATE")
    errors = sum(1 for r in results if r.status == "ERROR")
    st.success(f"Done! Imported: {imported} | Skipped duplicates: {skipped} | Errors: {errors}")


def _render_import_tab(db: ListingDB, filters: dict[str, Any]) -> None:
    st.subheader("Import Facebook Rental Screenshots")
    if not filters["api_key"]:
        st.warning("Please configure GEMINI_API_KEY in .env or in the left sidebar before importing.")

    col_upload, col_local = st.columns(2, gap="large")

    with col_upload:
        st.markdown("### 1. Drag & Drop Images")
        uploaded_files = st.file_uploader(
            "Select one or more screenshots",
            type=["jpg", "jpeg", "png", "webp"],
            accept_multiple_files=True,
        )
        reprocess_upload = st.checkbox("Reprocess duplicates", key="reprocess_upload")
        if st.button("Analyze Uploaded Images", type="primary", disabled=not uploaded_files or not filters["api_key"]):
            with tempfile.TemporaryDirectory() as tmp_dir:
                saved_paths: list[Path] = []
                for uf in uploaded_files:
                    dst = Path(tmp_dir) / uf.name
                    dst.write_bytes(uf.getbuffer())
                    saved_paths.append(dst)
                _run_batch_with_progress(
                    image_paths=saved_paths,
                    db=db,
                    api_key=filters["api_key"],
                    primary_model=filters["primary_model"],
                    reprocess=reprocess_upload,
                    allow_paid_fallback=filters["allow_paid_fallback"],
                )

    with col_local:
        st.markdown("### 2. Scan Local File or Folder")
        local_path = st.text_input(
            "Local File or Directory Path",
            placeholder="/Users/dinhbinhnguyen/Downloads/dalat_screenshots",
        )
        reprocess_local = st.checkbox("Reprocess duplicates", key="reprocess_local")
        if st.button("Scan Local Path", type="primary", disabled=not local_path.strip() or not filters["api_key"]):
            found = collect_image_paths([local_path.strip()])
            if not found:
                st.error("No supported images (.jpg, .jpeg, .png, .webp) found at the given path.")
            else:
                st.info(f"Found {len(found)} image(s).")
                _run_batch_with_progress(
                    image_paths=found,
                    db=db,
                    api_key=filters["api_key"],
                    primary_model=filters["primary_model"],
                    reprocess=reprocess_local,
                    allow_paid_fallback=filters["allow_paid_fallback"],
                )


def main() -> None:
    db = ListingDB()
    filters = _render_sidebar(db)

    st.title("Rental Screenshot Analyzer")
    tab_explore, tab_import = st.tabs(["Listings Explorer & Review", "Import Screenshots"])

    with tab_explore:
        _render_explorer_tab(db, filters)

    with tab_import:
        _render_import_tab(db, filters)


if __name__ == "__main__":
    main()
