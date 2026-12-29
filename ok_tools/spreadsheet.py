"""Texts of users in exports: never a formula in the office program."""

import re


FORMULA_START = ('=', '+', '-', '@', '\t', '\r')
# Phone and other numbers begin with + or - too and are harmless.
NUMBER = re.compile(r'[+-][\d\s().,/-]*')


def safe_cell(value):
    """Put an apostrophe before a text an office program would calculate."""
    if (isinstance(value, str) and value.lstrip(' ').startswith(FORMULA_START)
            and not NUMBER.fullmatch(value)):
        return f"'{value}"
    return value


def safe_dataset(dataset):
    """Copy of a tablib dataset with ``safe_cell`` for every value."""
    from tablib import Dataset
    return Dataset(*([safe_cell(value) for value in row] for row in dataset),
                   headers=dataset.headers, title=dataset.title)


def append_as_text(worksheet, row) -> None:
    """Append a row to an openpyxl sheet; '=...' stays text and unchanged."""
    worksheet.append(row)
    for cell in worksheet[worksheet.max_row]:
        if cell.data_type == 'f':
            cell.data_type = 's'
