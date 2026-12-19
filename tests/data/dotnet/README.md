# Test data: a small .NET assembly

`ClrLoader.dll` (10 KB) comes unchanged from the clr-loader 0.3.1 Python package (https://github.com/pythonnet/clr-loader,
MIT License, see `LICENSE-clr-loader.txt`). tests/test_gdg_dotnet.py reads its .NET metadata with Gaday DevGuide; it
is never loaded or run.
