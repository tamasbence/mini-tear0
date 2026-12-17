import hashlib

from services.common.naming import dataset_name, deterministic_path, file_name


def test_dids_follow_the_spec():
    assert dataset_name(7) == "run000007.raw"
    assert file_name(7, 3) == "run000007_lb0003.raw"


def test_deterministic_path_mirrors_rucio_hash_algorithm():
    md5 = hashlib.md5(b"data26_demo:run000001_lb0001.raw").hexdigest()
    assert deterministic_path("data26_demo", "run000001_lb0001.raw") == \
        f"data26_demo/{md5[:2]}/{md5[2:4]}/run000001_lb0001.raw"


def test_user_scopes_use_slashes():
    assert deterministic_path("user.alice", "f").startswith("user/alice/")
    assert deterministic_path("data.x", "f").startswith("data.x/")


def test_paths_differ_per_file():
    assert deterministic_path("s", "a") != deterministic_path("s", "b")
