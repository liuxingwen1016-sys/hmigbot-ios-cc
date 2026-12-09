//
//  I2HBundleProbe.m
//
//  DEBUG-only bundle integrity probe for physical device test evidence binding.
//

#import "I2HBundleProbe.h"
#if DEBUG
#import "I2HBundleHashCore.h"
#import <UIKit/UIKit.h>

@implementation I2HBundleProbe

+ (void)load {
    // Auto-register observer on class load - no app code modification needed
    [[NSNotificationCenter defaultCenter] addObserverForName:UIApplicationDidBecomeActiveNotification
                                                      object:nil
                                                       queue:[NSOperationQueue mainQueue]
                                                  usingBlock:^(NSNotification *note) {
        [self handleDidBecomeActive];
    }];
}

+ (void)handleDidBecomeActive {
    static dispatch_once_t onceToken;
    dispatch_once(&onceToken, ^{
        // Only execute probe once per app launch, on first foreground activation
        NSArray<NSString *> *arguments = [[NSProcessInfo processInfo] arguments];
        NSString *challenge = nil;

        for (NSUInteger i = 0; i + 1 < arguments.count; i++) {
            if ([arguments[i] isEqualToString:@"-I2HBundleProbeChallenge"]) {
                challenge = arguments[i + 1];
                break;
            }
        }

        if (challenge == nil || challenge.length == 0) {
            return; // No challenge provided, probe not requested
        }

        // Probe requested - execute on background queue to avoid blocking main thread
        dispatch_async(dispatch_get_global_queue(DISPATCH_QUEUE_PRIORITY_DEFAULT, 0), ^{
            [self executeProbeWithChallenge:challenge];
        });
    });
}

+ (void)executeProbeWithChallenge:(NSString *)challenge {
    @autoreleasepool {
        NSMutableDictionary *receipt = [NSMutableDictionary dictionary];

        // Record metadata
        receipt[@"probe_type"] = @"installed_bundle_hash";
        receipt[@"instrumented_variant"] = @"DEBUG_source_test_only";
        receipt[@"challenge"] = challenge;

        // Record timestamps at probe start
        NSDate *probeStartTime = [NSDate date];
        receipt[@"probe_start_utc"] = [self iso8601Timestamp:probeStartTime];
        receipt[@"pid"] = @([[NSProcessInfo processInfo] processIdentifier]);

        // Bundle metadata
        NSBundle *mainBundle = [NSBundle mainBundle];
        receipt[@"bundle_id"] = [mainBundle bundleIdentifier] ?: @"unknown";
        receipt[@"version"] = [mainBundle objectForInfoDictionaryKey:@"CFBundleShortVersionString"] ?: @"unknown";
        receipt[@"build"] = [mainBundle objectForInfoDictionaryKey:@"CFBundleVersion"] ?: @"unknown";

        // Verify foreground state at probe start
        __block UIApplicationState startState = UIApplicationStateBackground;
        dispatch_sync(dispatch_get_main_queue(), ^{
            startState = [[UIApplication sharedApplication] applicationState];
        });

        if (startState != UIApplicationStateActive) {
            // Not in foreground - write error receipt
            receipt[@"error"] = @"probe_not_in_foreground_at_start";
            receipt[@"application_state_at_start"] = @(startState);
            [self writeReceipt:receipt filename:@"i2h_bundle_probe_receipt_error.json"];
            return;
        }

        receipt[@"foreground_at_probe_start"] = @YES;
        receipt[@"application_state_at_start"] = @(startState);

        // Compute installed bundle hash using shared core (matches ios_evidence_protocol.py)
        NSURL *bundleURL = [mainBundle bundleURL];
        I2HBundleHashResult *hashResult = [I2HBundleHashCore computeHashAtURL:bundleURL];

        if (!hashResult.success) {
            // Hash computation failed - write error receipt
            receipt[@"error"] = @"bundle_hash_computation_failed";
            receipt[@"error_detail"] = [hashResult.error localizedDescription];
            [self writeReceipt:receipt filename:@"i2h_bundle_probe_receipt_error.json"];
            return;
        }

        receipt[@"installed_bundle_sha256"] = hashResult.sha256Hex;
        receipt[@"bundle_path"] = [bundleURL path] ?: @"unknown";

        // Record timestamp at probe end
        NSDate *probeEndTime = [NSDate date];
        receipt[@"probe_end_utc"] = [self iso8601Timestamp:probeEndTime];
        receipt[@"probe_duration_seconds"] = @([probeEndTime timeIntervalSinceDate:probeStartTime]);

        // Verify foreground state at probe end
        __block UIApplicationState endState = UIApplicationStateBackground;
        dispatch_sync(dispatch_get_main_queue(), ^{
            endState = [[UIApplication sharedApplication] applicationState];
        });

        if (endState != UIApplicationStateActive) {
            // Lost foreground during probe - write error receipt
            receipt[@"error"] = @"lost_foreground_during_probe";
            receipt[@"application_state_at_end"] = @(endState);
            [self writeReceipt:receipt filename:@"i2h_bundle_probe_receipt_error.json"];
            return;
        }

        receipt[@"foreground_at_probe_end"] = @YES;
        receipt[@"application_state_at_end"] = @(endState);

        // Write successful receipt to app's data container (Documents directory)
        [self writeReceipt:receipt filename:@"i2h_bundle_probe_receipt.json"];
    }
}

+ (void)writeReceipt:(NSDictionary *)receipt filename:(NSString *)filename {
    NSURL *documents = [[[NSFileManager defaultManager] URLsForDirectory:NSDocumentDirectory
                                                              inDomains:NSUserDomainMask] firstObject];
    NSURL *target = [documents URLByAppendingPathComponent:filename];
    NSError *error = nil;
    NSData *data = [NSJSONSerialization dataWithJSONObject:receipt options:NSJSONWritingPrettyPrinted error:&error];
    if (target && data && [data writeToURL:target options:NSDataWritingAtomic error:&error]) {
        NSLog(@"[I2HBundleProbe] Receipt written: %@", filename);
    } else {
        NSLog(@"[I2HBundleProbe] Receipt write failed: %@ (%@)", filename, error);
    }
}

+ (NSString *)iso8601Timestamp:(NSDate *)date {
    NSDateFormatter *formatter = [[NSDateFormatter alloc] init];
    formatter.locale = [NSLocale localeWithLocaleIdentifier:@"en_US_POSIX"];
    formatter.calendar = [[NSCalendar alloc] initWithCalendarIdentifier:NSCalendarIdentifierGregorian];
    formatter.dateFormat = @"yyyy-MM-dd'T'HH:mm:ss.SSS'Z'";
    formatter.timeZone = [NSTimeZone timeZoneWithName:@"UTC"];
    return [formatter stringFromDate:date];
}

@end
#endif
