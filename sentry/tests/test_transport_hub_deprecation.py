"""
Test for HttpTransport hub_cls deprecation and Hub context independence.

This test suite validates the following requirements:
- Test A: Reading hub_cls triggers DeprecationWarning
- Test B: Writing hub_cls triggers DeprecationWarning and takes effect  
- Test C: capture_envelope no longer depends on Hub context
"""
import pytest
import warnings
from collections import defaultdict
import sentry_sdk
from sentry_sdk.transport import HttpTransport
from sentry_sdk.envelope import Envelope


class TestHubClsDeprecation:
    """Test Point A: Reading hub_cls triggers deprecation warning."""
    
    def test_reading_hub_cls_triggers_deprecation_warning(self):
        """
        When accessing transport.hub_cls, it should:
        1. Trigger a DeprecationWarning
        2. The warning message should mention hub_cls is deprecated
        3. Return sentry_sdk.Hub by default
        """
        transport = HttpTransport(
            defaultdict(
                lambda: None,
                {
                    "dsn": "https://key@sentry.io/123",
                    "transport_queue_size": 100,
                },
            )
        )
        
        with warnings.catch_warnings(record=True) as caught_warnings:
            warnings.simplefilter("always")
            
            hub_cls = transport.hub_cls
            
        # Assert deprecation warning was triggered
        assert len(caught_warnings) == 1
        warning = caught_warnings[0]
        assert issubclass(warning.category, DeprecationWarning)
        assert "hub_cls" in str(warning.message).lower()
        assert "deprecated" in str(warning.message).lower()
        
        # Assert returns the expected default Hub class
        assert hub_cls is sentry_sdk.Hub

    def test_writing_hub_cls_triggers_deprecation_warning(self):
        """
        Test Point B: Writing hub_cls triggers deprecation warning and takes effect.
        
        When setting transport.hub_cls:
        1. Trigger a DeprecationWarning
        2. The assignment should actually take effect
        3. Reading it back should also trigger warning and return the custom value
        """
        transport = HttpTransport(
            defaultdict(
                lambda: None,
                {
                    "dsn": "https://key@sentry.io/123",
                    "transport_queue_size": 100,
                },
            )
        )
        
        # Create a dummy replacement class
        class CustomHub:
            pass
        
        # Write to hub_cls and capture warning
        with warnings.catch_warnings(record=True) as caught_warnings:
            warnings.simplefilter("always")
            
            transport.hub_cls = CustomHub
            
        # Assert write triggers deprecation warning
        assert len(caught_warnings) == 1
        warning = caught_warnings[0]
        assert issubclass(warning.category, DeprecationWarning)
        assert "hub_cls" in str(warning.message).lower()
        assert "deprecated" in str(warning.message).lower()
        
        # Read back the value (this should also trigger warning)
        with warnings.catch_warnings(record=True) as caught_warnings:
            warnings.simplefilter("always")
            
            retrieved_cls = transport.hub_cls
            
        # Assert read also triggers warning
        assert len(caught_warnings) == 1
        assert issubclass(caught_warnings[0].category, DeprecationWarning)
        
        # Assert the custom class was actually stored
        assert retrieved_cls is CustomHub


class TestCaptureEnvelopeHubIndependence:
    """Test Point C: capture_envelope no longer depends on Hub context."""
    
    def test_capture_envelope_does_not_use_hub_context(self):
        """
        Strategy 1: Use a spy Hub to verify context manager is not called.
        
        Replace hub_cls with a spy that tracks __enter__/__exit__ calls.
        Call capture_envelope and verify the Hub context manager was never entered.
        """
        transport = HttpTransport(
            defaultdict(
                lambda: None,
                {
                    "dsn": "https://key@sentry.io/123",
                    "transport_queue_size": 100,
                },
            )
        )
        
        # Create a spy Hub that tracks context manager usage
        # Need to use metaclass to make 'current' a class property
        class SpyHubMeta(type):
            @property
            def current(cls):
                return cls._get_current()
        
        class SpyHub(metaclass=SpyHubMeta):
            enter_count = 0
            exit_count = 0
            _instance = None
            
            @classmethod
            def _get_current(cls):
                if cls._instance is None:
                    cls._instance = cls()
                return cls._instance
            
            def __enter__(self):
                SpyHub.enter_count += 1
                return self
            
            def __exit__(self, exc_type, exc_val, exc_tb):
                SpyHub.exit_count += 1
                return False
        
        # Replace hub_cls with our spy (suppress the deprecation warning)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            transport.hub_cls = SpyHub
        
        # Create a minimal envelope
        envelope = Envelope()
        envelope.add_event({"message": "test"})
        
        # Reset counters before test
        SpyHub.enter_count = 0
        SpyHub.exit_count = 0
        
        # Call capture_envelope and wait for worker to process
        transport.capture_envelope(envelope)
        transport.flush(timeout=2.0)
        
        # Assert: Hub context manager should NOT have been used
        # This test WILL FAIL in the current implementation because
        # HttpTransport still uses `with hub:` pattern
        assert SpyHub.enter_count == 0, (
            f"capture_envelope should not enter Hub context, "
            f"but __enter__ was called {SpyHub.enter_count} times"
        )
        assert SpyHub.exit_count == 0, (
            f"capture_envelope should not exit Hub context, "
            f"but __exit__ was called {SpyHub.exit_count} times"
        )
    
    def test_capture_envelope_does_not_access_hub_current(self):
        """
        Strategy 2: Verify Hub.current is not accessed.
        
        Replace hub_cls with a class whose .current property raises an exception.
        Call capture_envelope and verify the exception is NOT raised.
        """
        transport = HttpTransport(
            defaultdict(
                lambda: None,
                {
                    "dsn": "https://key@sentry.io/123",
                    "transport_queue_size": 100,
                },
            )
        )
        
        # Create a Hub class that explodes when .current is accessed
        class ExplodingHubMeta(type):
            @property
            def current(cls):
                raise RuntimeError(
                    "Hub.current was accessed! "
                    "Transport should not depend on Hub context."
                )
        
        class ExplodingHub(metaclass=ExplodingHubMeta):
            pass
        
        # Replace hub_cls (suppress deprecation warning)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            transport.hub_cls = ExplodingHub
        
        # Create a minimal envelope
        envelope = Envelope()
        envelope.add_event({"message": "test"})
        
        # This should NOT raise RuntimeError if implementation is correct
        # This test WILL FAIL in current implementation because 
        # HttpTransport accesses hub_cls.current and raises RuntimeError
        transport.capture_envelope(envelope)
        transport.flush(timeout=2.0)
    
    def test_capture_internal_exceptions_still_protects(self):
        """
        Verify that _send_envelope and _flush_client_reports remain
        protected by capture_internal_exceptions context.
        
        Even after removing Hub dependency, internal exceptions should
        not propagate to caller.
        """
        transport = HttpTransport(
            defaultdict(
                lambda: None,
                {
                    "dsn": "https://key@sentry.io/123",
                    "transport_queue_size": 100,
                },
            )
        )
        
        # Monkeypatch _send_envelope to raise an exception
        def explosive_send(envelope):
            raise ValueError("Intentional error for testing protection")
        
        transport._send_envelope = explosive_send
        
        # Create an envelope
        envelope = Envelope()
        envelope.add_event({"message": "test"})
        
        # Call capture_envelope - should NOT propagate the exception
        # Exception should be caught by capture_internal_exceptions
        # No exception should be raised
        transport.capture_envelope(envelope)
        transport.flush(timeout=2.0)
