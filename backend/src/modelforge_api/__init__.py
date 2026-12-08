"""ITWorx ModelForge control plane.

The version is derived from the repository's VERSION file rather than declared again here. Four
independent copies of the product version is three chances to publish a release that misdescribes
itself, which is exactly the class of mistake a release gate is supposed to make impossible.
"""

from modelforge_api.domain.release import PRODUCT_VERSION

__all__ = ["__version__"]
__version__ = PRODUCT_VERSION
