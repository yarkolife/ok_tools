def build_text_fdf(fields):
    """Encode license form fields as FDF text strings for PDFtk."""
    # PDF literal strings interpret individual bytes as delimiters, even
    # inside UTF-16 (e.g. U+2728 ends in 0x28). Hex strings avoid escaping.
    def text(value):
        return '<FEFF' + str(value).encode('utf-16-be').hex() + '>'

    entries = ''.join(
        f'<</T{text(key)}/V{text(value)}/ClrF 2/ClrFf 1>>'
        for key, value in fields
    )
    return (
        '%FDF-1.2\n1 0 obj\n'
        f'<</FDF<</Fields[{entries}]>>>>\n'
        'endobj\ntrailer\n<</Root 1 0 R>>\n%%EOF\n'
    ).encode('ascii')
