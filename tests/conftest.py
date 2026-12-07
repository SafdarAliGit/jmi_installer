def pytest_addoption(parser):
    parser.addoption("--run-installer", action="store_true", help="run slow installer integration tests (needs a built payload)")
