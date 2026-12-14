
import os
import json

from .preprocessing import normalize_record
from .forward_index import iter_forward_index, file_fingerprint


# Each row stores: doc_id, doc_len, rating, helpful_vote, timestamp, offset
# Offset tells where the review starts in the dataset file.
# Offset -1 indicates a dynamically added document stored in new_documents.jsonl.

DEFAULT_NEW_DOCS_PATH = "index_data/new_documents.jsonl"


def write_json_atomic(data, path):
    """Save JSON safely using a temporary file first."""

    # Create the folder if it does not exist.
    folder = os.path.dirname(path)
    if folder:
        os.makedirs(folder, exist_ok=True)

    # Write to a temporary file to protect the original file.
    tmp = path + '.tmp'

    try:
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(data, f, separators=(',', ':'))

        # Replace the original file after writing is complete.
        os.replace(tmp, path)

    except BaseException:
        # Remove the temporary file if something goes wrong.
        if os.path.exists(tmp):
            os.remove(tmp)
        raise


def find_offsets(source_path):
    """Find the starting byte position of each valid review."""

    offsets = {}
    position = 0

    # Binary mode gives the exact byte positions in the file.
    with open(source_path, 'rb') as f:
        for line in f:
            text = line.strip()

            # Skip empty lines.
            if text:
                try:
                    # Parse and validate the review with the same rules
                    # that iter_records uses.
                    raw = json.loads(text)
                    record = normalize_record(raw)
                    doc_id = record["doc_id"]

                except (ValueError, KeyError, TypeError):
                    # Skip invalid records.
                    doc_id = None

                if doc_id is not None:

                    # Each valid document must have a unique ID.
                    if doc_id in offsets:
                        raise ValueError(
                            f"doc_id {doc_id} appears twice in {source_path}"
                        )

                    # Save the starting byte position of this review.
                    offsets[doc_id] = position

            # Move to the starting position of the next line.
            position += len(line)

    return offsets


def build_doc_table(source_path, forward_path, table_path, meta_path):
    """Build the document table using the dataset and Forward Index."""

    # Find the position of every valid review in the dataset.
    offsets = find_offsets(source_path)

    rows = []
    seen_doc_ids = set()

    # Read document information from the Forward Index.
    for entry in iter_forward_index(forward_path):
        doc_id = entry["doc_id"]

        # Detect duplicate IDs in the Forward Index.
        if doc_id in seen_doc_ids:
            raise ValueError(f"Duplicate doc_id {doc_id} in Forward Index")

        seen_doc_ids.add(doc_id)

        # Make sure this document exists in the original dataset.
        if doc_id not in offsets:
            raise ValueError(
                f"doc {doc_id} is in the Forward Index but not in the dataset"
            )

        # Store document details along with its file position.
        rows.append([
            doc_id,
            entry["doc_len"],
            entry["rating"],
            entry["helpful_vote"],
            entry["timestamp"],
            offsets[doc_id],
        ])

    # Do not save an empty document table.
    if not rows:
        raise ValueError("The Forward Index is empty")

    # Make sure no valid dataset document is missing from the Forward Index.
    missing_docs = set(offsets) - seen_doc_ids

    if missing_docs:
        raise ValueError(
            f"{len(missing_docs)} valid dataset documents are missing "
            "from the Forward Index"
        )

    # Save all document rows.
    write_json_atomic(rows, table_path)

    # Save information used to check whether the table is still valid.
    meta = {
        "num_docs": len(rows),
        "source": os.path.basename(source_path),
        "source_sha256": file_fingerprint(source_path),
        "forward_sha256": file_fingerprint(forward_path),
        "table_size_bytes": os.path.getsize(table_path),
    }

    write_json_atomic(meta, meta_path)

    return meta


def doc_table_is_current(source_path, forward_path, table_path, meta_path):
    """Check whether the saved document table is still up to date."""

    try:
        # All four files must exist.
        if not (
            os.path.exists(table_path)
            and os.path.exists(meta_path)
            and os.path.exists(source_path)
            and os.path.exists(forward_path)
        ):
            return False, "required file is missing"

        # Load the saved metadata.
        with open(meta_path, 'r', encoding='utf-8') as f:
            meta = json.load(f)

        # Make sure the metadata has the correct format.
        if not isinstance(meta, dict):
            return False, "invalid metadata format"

        # Check whether the table was built from the same dataset.
        if meta.get("source") != os.path.basename(source_path):
            return False, "built from a different dataset file"

        # Check whether the dataset has changed.
        if meta.get("source_sha256") != file_fingerprint(source_path):
            return False, "the dataset changed since it was built"

        # Check whether the Forward Index has changed.
        if meta.get("forward_sha256") != file_fingerprint(forward_path):
            return False, "the Forward Index changed since it was built"

        # Check whether the saved table has been modified.
        if meta.get("table_size_bytes") != os.path.getsize(table_path):
            return False, "the table file changed or is incomplete"

        return True, "up to date"

    except (OSError, ValueError, TypeError):
        # Treat missing, unreadable or corrupted files as outdated.
        return False, "could not verify the document table"


def load_doc_table(path):
    """Load the document table as a dictionary for quick access."""

    with open(path, 'r', encoding='utf-8') as f:
        rows = json.load(f)

    # Make sure the saved data is a list.
    if not isinstance(rows, list):
        raise ValueError("Invalid document table format")

    table = {}

    for row in rows:

        # Each row must contain six values.
        if not isinstance(row, list) or len(row) != 6:
            raise ValueError("Invalid row in document table")

        doc_id, doc_len, rating, helpful_vote, timestamp, offset = row

        # Check that the whole-number fields are real integers.
        if (
            type(doc_id) is not int
            or type(doc_len) is not int
            or type(helpful_vote) is not int
            or type(timestamp) is not int
            or type(offset) is not int
        ):
            raise ValueError("Invalid values in document table")

        # Rating must be a number, and lengths and votes cannot be negative.
        # Offset can be -1 for dynamically added documents.
        if (
            type(rating) not in (int, float)
            or doc_len < 0
            or helpful_vote < 0
            or offset < -1
        ):
            raise ValueError("Invalid values in document table")

        # Each document ID must be unique.
        if doc_id in table:
            raise ValueError(f"Duplicate doc_id {doc_id} in document table")

        # Store the remaining information as a tuple.
        table[doc_id] = (
            doc_len,
            rating,
            helpful_vote,
            timestamp,
            offset
        )

    return table


def read_documents(source_path, table, doc_ids, new_docs_path=DEFAULT_NEW_DOCS_PATH):
    """Read selected reviews directly from dataset or dynamic store using offsets."""

    documents = []
    dynamic_cache = None

    with open(source_path, 'rb') as f:

        for doc_id in doc_ids:

            # Find the file position of the requested document.
            row = table.get(doc_id)

            if row is None:
                raise KeyError(
                    f"doc {doc_id} is not in the document table"
                )

            # Get the saved file position.
            offset = row[4]

            # Check that the offset is valid.
            if type(offset) is not int or offset < -1:
                raise ValueError(f"Invalid offset for doc {doc_id}")

            # Dynamically added document (stored in new_documents.jsonl)
            if offset == -1:
                if dynamic_cache is None:
                    dynamic_cache = {}
                    if os.path.exists(new_docs_path):
                        with open(new_docs_path, 'r', encoding='utf-8') as nf:
                            for line in nf:
                                line = line.strip()
                                if line:
                                    rec = normalize_record(json.loads(line))
                                    dynamic_cache[rec["doc_id"]] = rec

                if doc_id not in dynamic_cache:
                    raise ValueError(
                        f"Dynamic doc {doc_id} not found in {new_docs_path}"
                    )

                documents.append(dynamic_cache[doc_id])
                continue

            # Jump directly to the review in the original dataset.
            f.seek(offset)

            # Read the review line.
            line = f.readline()

            if not line:
                raise ValueError(
                    f"Could not read doc {doc_id}. Rebuild the document table."
                )

            try:
                # Convert the JSON line into a normalized review.
                record = normalize_record(json.loads(line))

            except (ValueError, KeyError, TypeError) as e:
                raise ValueError(
                    f"Could not read doc {doc_id}. Rebuild the document table."
                ) from e

            # Make sure the offset points to the correct review.
            if record["doc_id"] != doc_id:
                raise ValueError(
                    f"The offset of doc {doc_id} points to doc "
                    f"{record['doc_id']}. Rebuild the document table."
                )

            documents.append(record)

    return documents