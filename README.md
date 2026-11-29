# DSA Search Engine

This project is a search engine developed as part of our Data Structures and Algorithms course.

It uses the Amazon Reviews 2023 dataset (Video Games category), containing 55,000 cleaned reviews.

## Features

- Lexicon creation
- Forward Index
- Inverted Index
- Single-word search
- Multiple-word AND search
- Document frequency tracking
- Term frequency, title occurrence and word position storage
- Sample and full dataset support

## Project Structure

```text
WEB-SEARCH-ENGINE/
│
├── Notebooks/
│   ├── 01-Data-Cleaning.ipynb
│   └── 02-Lexicon-and-Indexes.ipynb
│
├── src/
│   ├── __init__.py
│   ├── preprocessing.py
│   ├── lexicon.py
│   ├── forward_index.py
│   ├── inverted_index.py
│   ├── barrels.py
│   └── search.py
│
├── data/
│   └── sample_dataset.jsonl
│
├── README.md
└── .gitignore
```

The datasets and prebuilt index files are provided separately through Google Drive.

## Dataset

Two datasets are used:

- Sample dataset: 400 reviews
- Full dataset: 55,000 reviews

Each review contains information such as its title, text, rating, helpful votes and timestamp.

## Technologies Used

- Python
- Google Colab
- JSON and JSONL files
- NLTK

## How to Run

1. Download or copy the project folder from Google Drive.
2. Open `02-Lexicon-and-Indexes.ipynb` in Google Colab.
3. Mount Google Drive when requested.
4. Make sure the datasets, source files and index files are in their correct folders.
5. Run the notebook cells in order.

## Dataset Selection

In the notebook, use:

```python
USE_SAMPLE = True
```

to work with the 400-review sample.

Use:

```python
USE_SAMPLE = False
```

to work with the full 55,000-review dataset.

Set `REBUILD = False` to load existing indexes when they are up to date.

## Index Files

The prebuilt indexes are stored separately for the sample and full datasets.

Each index folder contains:

- Lexicon
- Forward Index
- Inverted Index
- Index metadata files

These files allow the indexes to be loaded without rebuilding them.

## Team Project

Developed as a group project for the Data Structures and Algorithms course at NUST.
