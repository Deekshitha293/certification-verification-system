from certverify.platforms import udemy


def test_candidate_ids_fix_common_ocr_errors():
    text = ("Certificate no: UC-17dc3272-a4b5 -44a6-8cb2-cdbic8f66402\n"
            "Certificate url: ude.my/UC-21e13717-f6ea-4881-bitf-91097be76485")
    ids = [cid for cid, _ in udemy.candidate_ids(text)]
    assert "UC-17dc3272-a4b5-44a6-8cb2-cdb1c8f66402" in ids
    assert "UC-21e13717-f6ea-4881-b1ff-91097be76485" in ids or "UC-21e13717-f6ea-4881-b11f-91097be76485" in ids


def test_ambiguous_variants_cover_c_e_confusion():
    variants = udemy.ambiguous_variants("UC-17de3272-a4b5-44a6-8cb2-cdb1c8f66402")
    assert "UC-17dc3272-a4b5-44a6-8cb2-cdb1c8f66402" in variants


def test_parse_text():
    text = ("Certificate no: UC-x\nCERTIFICATE OF COMPLETION\nData Analysis with Pandas and\nPython\n"
            "Instructors Boris\nDurgesh Samariya\nDate Sept. 25, 2021\nLength 20.5 total hours")
    rec = udemy.parse_text(text)
    assert rec.name == "Durgesh Samariya"
    assert rec.course == "Data Analysis with Pandas and Python"
    assert rec.date == "Sept. 25, 2021"
