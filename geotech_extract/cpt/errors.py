"""Custom exceptions for unsuccessful CPT extraction attempts."""


class FileProcessingError(Exception):
    """Custom exception class for file processing errors.

    This exception is raised when there is an error related to file processing,
    such as issues with reading or parsing files.

    Attributes:
        Inherits all attributes from the base Exception class.

    """


class InvalidExcelFileError(Exception):
    """Indicates that an invalid Excel file was encountered.

    Attributes:
        Inherits all attributes from the base Exception class.

    """
